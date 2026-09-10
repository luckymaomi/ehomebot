'use strict';

// Read-only rich-media observer. It hooks only the already verified SENDMSG
// methods and Winsock send boundaries. It never calls a client function and
// never changes arguments, memory, return values, or control flow.
const MODULE = 'eIMCommon.dll';
const SNAPSHOT_SIZE = 0x810;
const common = Process.getModuleByName(MODULE);

function findExport(module, name) {
  if (typeof module.findExportByName === 'function') return module.findExportByName(name);
  if (typeof module.getExportByName === 'function') {
    try { return module.getExportByName(name); } catch (_) { return null; }
  }
  return null;
}

function moduleFor(address) {
  try {
    const module = Process.findModuleByAddress(address);
    if (!module) return null;
    return {name: module.name, base: module.base.toString(), offset: address.sub(module.base).toString()};
  } catch (_) { return null; }
}

function pointerValue(address) {
  return address && !address.isNull() ? address.toString() : null;
}

function backtrace(context) {
  try {
    return Thread.backtrace(context, Backtracer.ACCURATE)
      .slice(0, 12)
      .map((address) => ({address: address.toString(), module: moduleFor(address)}));
  } catch (_) { return []; }
}

function snapshot(pointer) {
  if (!pointer || pointer.isNull()) return null;
  try { return pointer.readByteArray(SNAPSHOT_SIZE); } catch (_) { return null; }
}

const targets = [
  {name: 'ParseJson', symbol: '?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z'},
  {name: 'hton', symbol: '?hton@SENDMSG@@QAEXXZ'},
  {name: 'len', symbol: '?len@SENDMSG@@QAEHXZ'},
];

for (const target of targets) {
  const address = findExport(common, target.symbol);
  if (!address) {
    send({event: 'missing_export', function: target.name, symbol: target.symbol, module: MODULE});
    continue;
  }
  send({event: 'hooked', function: target.name, address: address.toString(), module: MODULE, read_only: true});
  Interceptor.attach(address, {
    onEnter(args) {
      this.pointer = this.context.ecx;
      this.returnAddress = this.returnAddress;
      this.at = new Date().toISOString();
      this.argument0 = args[0] || null;
      send({
        event: 'sendmsg_call',
        function: target.name,
        phase: 'enter',
        at: this.at,
        this_pointer: pointerValue(this.pointer),
        argument0: pointerValue(this.argument0),
        return_address: pointerValue(this.returnAddress),
        caller: moduleFor(this.returnAddress),
        backtrace: backtrace(this.context),
      });
    },
    onLeave(retval) {
      const payload = {
        event: 'sendmsg_call',
        function: target.name,
        phase: 'leave',
        at: new Date().toISOString(),
        this_pointer: pointerValue(this.pointer),
        return_address: pointerValue(this.returnAddress),
        caller: moduleFor(this.returnAddress),
        read_only: true,
      };
      if (target.name === 'len') payload.return_value = retval.toInt32();
      send(payload, snapshot(this.pointer));
    },
  });
}

for (const name of ['send', 'WSASend']) {
  const ws2 = Process.findModuleByName('WS2_32.dll') || Process.findModuleByName('Ws2_32.dll');
  const address = ws2 ? findExport(ws2, name) : null;
  if (!address) {
    send({event: 'missing_network_export', function: name, module: 'WS2_32.dll'});
    continue;
  }
  send({event: 'hooked_network', function: name, address: address.toString(), module: 'WS2_32.dll', read_only: true});
  Interceptor.attach(address, {
    onEnter(args) {
      const payload = {
        event: 'network_send',
        function: name,
        socket: pointerValue(args[0]),
        caller: moduleFor(this.returnAddress),
        return_address: pointerValue(this.returnAddress),
        backtrace: backtrace(this.context),
        read_only: true,
      };
      if (name === 'send') {
        try { payload.length = args[2].toInt32(); } catch (_) { payload.length = null; }
      } else {
        // The current Qt5Network call site does not expose a stable Frida
        // argument layout for WSASend on this client build. Do not publish a
        // stack/register value as a buffer count; the hook is only a transport
        // boundary indicator until a callsite-specific ABI probe is closed.
        payload.buffer_count = null;
        payload.declared_length = null;
        payload.argument_layout = 'unverified';
      }
      send(payload);
    },
  });
}

send({
  event: 'probe_ready',
  module: MODULE,
  hooks: targets.map((target) => target.name),
  network_hooks: ['send', 'WSASend'],
  snapshot_size: SNAPSHOT_SIZE,
  read_only: true,
});
