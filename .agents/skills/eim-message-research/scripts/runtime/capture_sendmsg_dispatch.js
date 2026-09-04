'use strict';

// The candidate entry offset is derived from a prior, read-only callsite
// analysis. Direct SENDMSG export hooks are the authoritative observation
// points; the candidate remains attached only to test that inference. This
// Binary captures are returned to the Python wrapper and stored only under the
// ignored research-output directory; they are never rendered in the terminal.
const candidateEntryOffset = __CANDIDATE_ENTRY_OFFSET__;
const SENDMSG_SIZE = 0x810;
const ARGUMENT_SNAPSHOT_SIZE = 0x20;
const MAX_NETWORK_CAPTURE = 1024 * 1024;
const eim = Process.getModuleByName('eIM.exe');
const common = Process.getModuleByName('eIMCommon.dll');
const ws2 = Process.getModuleByName('WS2_32.dll');

function findExport(module, name) {
  if (typeof module.findExportByName === 'function') return module.findExportByName(name);
  if (typeof module.getExportByName === 'function') {
    try { return module.getExportByName(name); } catch (_) { return null; }
  }
  return null;
}

function moduleFor(address) {
  const module = Process.findModuleByAddress(address);
  if (!module) return null;
  return {name: module.name, base: module.base.toString(), offset: address.sub(module.base).toString()};
}

function backtrace(context) {
  return Thread.backtrace(context, Backtracer.ACCURATE)
    .slice(0, 12)
    .map((address) => ({address: address.toString(), module: moduleFor(address)}));
}

function fuzzyBacktrace(context) {
  return Thread.backtrace(context, Backtracer.FUZZY)
    .slice(0, 20)
    .map((address) => ({address: address.toString(), module: moduleFor(address)}));
}

function readBytes(address, size) {
  if (!address || address.isNull() || size <= 0) return null;
  try { return address.readByteArray(size); } catch (_) { return null; }
}

function stackArgument(context, index) {
  try { return context.esp.add(4 + index * Process.pointerSize).readPointer(); } catch (_) { return null; }
}

function pointerValue(address) {
  return address && !address.isNull() ? address.toString() : null;
}

const getpeernameAddress = ws2.findExportByName('getpeername');
const getpeername = getpeernameAddress
  ? new NativeFunction(getpeernameAddress, 'int', ['pointer', 'pointer', 'pointer'])
  : null;

function swap16(value) {
  return ((value & 0xff) << 8) | ((value >>> 8) & 0xff);
}

function peerAddress(socket) {
  if (!getpeername) return null;
  try {
    const address = Memory.alloc(32);
    const length = Memory.alloc(4);
    length.writeS32(32);
    if (getpeername(socket, address, length) !== 0 || address.readU16() !== 2) return null;
    const port = swap16(address.add(2).readU16());
    const octets = [4, 5, 6, 7].map((offset) => address.add(offset).readU8());
    return {family: 'ipv4', host: octets.join('.'), port};
  } catch (_) {
    return null;
  }
}

function wsabufLengths(buffers, count) {
  const lengths = [];
  let total = 0;
  const cappedCount = Math.min(count, 32);
  try {
    for (let index = 0; index < cappedCount; index++) {
      const length = buffers.add(index * 8).readU32();
      lengths.push(length);
      total += length;
    }
  } catch (_) {
    return {buffer_count: count, buffer_lengths: null, declared_length: null};
  }
  return {buffer_count: count, buffer_lengths: lengths, declared_length: total, truncated: count > cappedCount};
}

function wsabufPayload(buffers, count, declaredLength) {
  if (!buffers || buffers.isNull() || !declaredLength) {
    return {data: null, captured_length: 0, payload_truncated: false};
  }
  const captureLength = Math.min(declaredLength, MAX_NETWORK_CAPTURE);
  const capture = Memory.alloc(captureLength);
  let copied = 0;
  try {
    for (let index = 0; index < count && copied < captureLength; index++) {
      const item = buffers.add(index * 2 * Process.pointerSize);
      const length = item.readU32();
      const address = item.add(Process.pointerSize).readPointer();
      const amount = Math.min(length, captureLength - copied);
      if (amount > 0) Memory.copy(capture.add(copied), address, amount);
      copied += amount;
    }
    return {
      data: capture.readByteArray(copied),
      captured_length: copied,
      payload_truncated: copied < declaredLength,
    };
  } catch (_) {
    return {data: null, captured_length: 0, payload_truncated: declaredLength > 0};
  }
}

const sendmsgExports = [
  {name: 'ParseJson', symbol: '?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z'},
  {name: 'hton', symbol: '?hton@SENDMSG@@QAEXXZ'},
  {name: 'len', symbol: '?len@SENDMSG@@QAEHXZ'},
];

for (const target of sendmsgExports) {
  const address = findExport(common, target.symbol);
  if (!address) {
    send({event: 'missing_export', function: target.name, symbol: target.symbol, module: common.name});
    continue;
  }
  send({event: 'hooked_sendmsg', function: target.name, address: address.toString(), module: moduleFor(address), read_only: true});
  Interceptor.attach(address, {
    onEnter() {
      this.callerAddress = this.returnAddress;
      this.sendmsgPointer = this.context.ecx;
      this.argument0 = stackArgument(this.context, 0);
      const payload = {
        event: 'sendmsg_call',
        function: target.name,
        phase: 'enter',
        at: new Date().toISOString(),
        this_pointer: pointerValue(this.sendmsgPointer),
        argument0: pointerValue(this.argument0),
        return_address: this.callerAddress.toString(),
        caller: moduleFor(this.callerAddress),
        backtrace: backtrace(this.context),
        fuzzy_backtrace: fuzzyBacktrace(this.context),
        capture_kind: 'sendmsg_structure',
      };
      send(payload, readBytes(this.sendmsgPointer, SENDMSG_SIZE));
      if (target.name === 'ParseJson') {
        send({
          event: 'argument_snapshot',
          owner: 'sendmsg_call',
          function: target.name,
          phase: 'enter',
          at: payload.at,
          argument_index: 0,
          address: pointerValue(this.argument0),
          capture_kind: 'qjsonobject_shallow',
        }, readBytes(this.argument0, ARGUMENT_SNAPSHOT_SIZE));
      }
    },
    onLeave(result) {
      const payload = {
        event: 'sendmsg_call',
        function: target.name,
        phase: 'leave',
        at: new Date().toISOString(),
        this_pointer: pointerValue(this.sendmsgPointer),
        return_address: this.callerAddress.toString(),
        caller: moduleFor(this.callerAddress),
        capture_kind: 'sendmsg_structure',
      };
      if (target.name === 'len') payload.result = result.toInt32();
      send(payload, readBytes(this.sendmsgPointer, SENDMSG_SIZE));
    },
  });
}

const candidateEntry = eim.base.add(ptr(candidateEntryOffset));
send({event: 'hooked_candidate_entry', entry: candidateEntry.toString(), module: moduleFor(candidateEntry), read_only: true});
Interceptor.attach(candidateEntry, {
  onEnter() {
    this.callerAddress = this.returnAddress;
    send({
      event: 'sendmsg_candidate_entry',
      phase: 'enter',
      at: new Date().toISOString(),
      entry: candidateEntry.toString(),
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
      backtrace: backtrace(this.context),
      fuzzy_backtrace: fuzzyBacktrace(this.context),
    });
  },
  onLeave() {
    send({
      event: 'sendmsg_candidate_entry',
      phase: 'leave',
      at: new Date().toISOString(),
      entry: candidateEntry.toString(),
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
    });
  },
});

const ipcExports = common.enumerateExports().filter((item) =>
  item.type === 'function' &&
  item.name.includes('sendDataToServer@eIMIPCClientBase')
);
if (ipcExports.length === 0) {
  send({event: 'missing_ipc_export', function: 'eIMIPCClientBase::sendDataToServer', module: common.name});
}
for (const target of ipcExports) {
  send({event: 'hooked_ipc', function: 'eIMIPCClientBase::sendDataToServer', symbol: target.name, address: target.address.toString(), read_only: true});
  Interceptor.attach(target.address, {
    onEnter() {
      this.callerAddress = this.returnAddress;
      this.argument0 = stackArgument(this.context, 0);
      const at = new Date().toISOString();
      send({
        event: 'ipc_send',
        function: 'eIMIPCClientBase::sendDataToServer',
        phase: 'enter',
        at,
        this_pointer: pointerValue(this.context.ecx),
        argument0: pointerValue(this.argument0),
        return_address: this.callerAddress.toString(),
        caller: moduleFor(this.callerAddress),
        backtrace: backtrace(this.context),
        fuzzy_backtrace: fuzzyBacktrace(this.context),
      });
      send({
        event: 'argument_snapshot',
        owner: 'ipc_send',
        function: 'eIMIPCClientBase::sendDataToServer',
        phase: 'enter',
        at,
        argument_index: 0,
        address: pointerValue(this.argument0),
        capture_kind: 'qjsonobject_shallow',
      }, readBytes(this.argument0, ARGUMENT_SNAPSHOT_SIZE));
    },
    onLeave() {
      send({
        event: 'ipc_send',
        function: 'eIMIPCClientBase::sendDataToServer',
        phase: 'leave',
        at: new Date().toISOString(),
        return_address: this.callerAddress.toString(),
        caller: moduleFor(this.callerAddress),
      });
    },
  });
}

const wsasendAddress = findExport(ws2, 'WSASend');
if (wsasendAddress) {
  send({event: 'hooked_network', function: 'WSASend', address: wsasendAddress.toString(), read_only: true});
  Interceptor.attach(wsasendAddress, {
    onEnter(args) {
      this.at = new Date().toISOString();
      this.socket = args[0];
      this.byteCount = args[3];
      this.details = wsabufLengths(args[1], args[2].toUInt32());
      const capture = wsabufPayload(args[1], args[2].toUInt32(), this.details.declared_length);
      this.payload = capture.data;
      this.capturedLength = capture.captured_length;
      this.payloadTruncated = capture.payload_truncated;
      this.peer = peerAddress(args[0]);
      this.caller = moduleFor(this.returnAddress);
      this.trace = backtrace(this.context);
      this.fuzzyTrace = fuzzyBacktrace(this.context);
    },
    onLeave(result) {
      let reportedLength = null;
      if (result.toInt32() === 0 && this.byteCount && !this.byteCount.isNull()) {
        try { reportedLength = this.byteCount.readU32(); } catch (_) { reportedLength = null; }
      }
      send({
        event: 'network_send',
        function: 'WSASend',
        phase: 'leave',
        at: this.at,
        result: result.toInt32(),
        socket: this.socket.toString(),
        peer: this.peer,
        reported_length: reportedLength,
        caller: this.caller,
        backtrace: this.trace,
        fuzzy_backtrace: this.fuzzyTrace,
        capture_kind: 'wsabuf_payload',
        captured_length: this.capturedLength,
        payload_truncated: this.payloadTruncated,
        ...this.details,
      }, this.payload);
    },
  });
}
