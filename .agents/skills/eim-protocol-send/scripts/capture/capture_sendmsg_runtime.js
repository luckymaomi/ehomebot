'use strict';

// Read-only runtime capture. It never changes arguments, memory, return values,
// or control flow. Binary snapshots are emitted as Frida data blocks so the
// Python wrapper can persist them outside the repository history.
const MODULE = 'eIMCommon.dll';
const SNAPSHOT_SIZE = 0x810;
const commonModule = Process.getModuleByName(MODULE);

function findExport(module, name) {
  // Frida versions differ on the static Module.findExportByName helper; the
  // instance API is available in the versions used by this project.
  if (typeof module.findExportByName === 'function') return module.findExportByName(name);
  if (typeof module.getExportByName === 'function') {
    try { return module.getExportByName(name); } catch (_) { return null; }
  }
  return null;
}

const targets = [
  {name: 'ParseJson', address: findExport(commonModule, '?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z')},
  {name: 'hton', address: findExport(commonModule, '?hton@SENDMSG@@QAEXXZ')},
  {name: 'len', address: findExport(commonModule, '?len@SENDMSG@@QAEHXZ')},
];

function ptrValue(value) {
  return value && !value.isNull() ? value.toString() : null;
}

function moduleFor(address) {
  try {
    const module = Process.findModuleByAddress(address);
    if (!module) return null;
    return {name: module.name, base: module.base.toString(), offset: address.sub(module.base).toString()};
  } catch (_) {
    return null;
  }
}

function backtrace(context) {
  return Thread.backtrace(context, Backtracer.ACCURATE)
    .slice(0, 12)
    .map((address) => ({address: address.toString(), module: moduleFor(address)}));
}

function snapshot(pointer) {
  if (!pointer || pointer.isNull()) return null;
  try {
    return pointer.readByteArray(SNAPSHOT_SIZE);
  } catch (_) {
    return null;
  }
}

function emitCall(target, state, phase, context, pointer) {
  const payload = {
    event: 'sendmsg_call',
    function: target.name,
    phase,
    at: new Date().toISOString(),
    this_pointer: ptrValue(pointer),
    return_address: ptrValue(state.returnAddress),
    caller: state.returnAddress ? moduleFor(state.returnAddress) : null,
    backtrace: backtrace(context),
    snapshot_size: SNAPSHOT_SIZE,
  };
  const data = snapshot(pointer);
  send(payload, data);
}

for (const target of targets) {
  if (!target.address) {
    send({event: 'missing_export', function: target.name, module: MODULE});
    continue;
  }
  send({event: 'hooked', function: target.name, address: target.address.toString(), module: MODULE});
  Interceptor.attach(target.address, {
    onEnter(args) {
      const pointer = this.context.ecx;
      this.__sendmsg = {returnAddress: this.returnAddress, pointer};
      emitCall(target, this.__sendmsg, 'enter', this.context, pointer);
    },
    onLeave(retval) {
      if (!this.__sendmsg) return;
      emitCall(target, this.__sendmsg, 'leave', this.context, this.__sendmsg.pointer);
      if (target.name === 'len') {
        send({event: 'len_return', value: retval.toInt32()});
      }
    },
  });
}

// Capture low-level network send boundaries to identify whether the final
// transport is Qt TCP, Winsock, or another IPC layer. Only sizes and hashes are
// emitted; payload bytes are not recorded here.
for (const name of ['send', 'WSASend']) {
  const ws2 = Process.findModuleByName('Ws2_32.dll');
  const address = ws2 ? findExport(ws2, name) : null;
  if (!address) continue;
  send({event: 'hooked_network', function: name, address: address.toString()});
  Interceptor.attach(address, {
    onEnter(args) {
      let length = null;
      if (name === 'send') {
        length = args[2].toInt32();
      } else {
        length = null;
      }
      send({
        event: 'network_send',
        function: name,
        socket: args[0].toString(),
        length,
        caller: moduleFor(this.returnAddress),
        backtrace: backtrace(this.context),
      });
    },
  });
}
