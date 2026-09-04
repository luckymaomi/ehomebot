'use strict';

// The builder entry is derived from the prior read-only callsite analysis.
// Other internal offsets are confirmed for client 8.16.020 by runtime
// disassembly. Binary captures are stored only under ignored research-output.
const builderEntryOffset = __BUILDER_ENTRY_OFFSET__;
const DISPATCHER_OFFSET = 0x332540;
const AES_ENCRYPT_OFFSET = 0x30e0b0;
const TRANSPORT_FRAME_OFFSET = 0x310000;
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

function stackArgumentAddress(context, index) {
  try { return context.esp.add(4 + index * Process.pointerSize); } catch (_) { return null; }
}

function pointerValue(address) {
  return address && !address.isNull() ? address.toString() : null;
}

function qByteArraySnapshot(object) {
  if (!object || object.isNull()) return {data: null, size: null, error: 'null_object'};
  try {
    const dataObject = object.readPointer();
    const size = dataObject.add(4).readS32();
    const offset = dataObject.add(12).readS32();
    if (size < 0 || size > MAX_NETWORK_CAPTURE || offset < 0 || offset > MAX_NETWORK_CAPTURE) {
      return {data: null, size, offset, error: 'invalid_qbytearray_layout'};
    }
    return {
      data: size > 0 ? dataObject.add(offset).readByteArray(size) : null,
      size,
      offset,
      data_object: dataObject.toString(),
      data_address: dataObject.add(offset).toString(),
    };
  } catch (error) {
    return {data: null, size: null, error: String(error)};
  }
}

function sendQByteArray(payload, object) {
  const snapshot = qByteArraySnapshot(object);
  send({
    ...payload,
    qbytearray_object: pointerValue(object),
    qbytearray_size: snapshot.size,
    qbytearray_offset: snapshot.offset === undefined ? null : snapshot.offset,
    qbytearray_data_object: snapshot.data_object || null,
    qbytearray_data_address: snapshot.data_address || null,
    capture_error: snapshot.error || null,
  }, snapshot.data);
}

function verifyEntry(address, expected, name) {
  for (let index = 0; index < expected.length; index++) {
    if (address.add(index).readU8() !== expected[index]) {
      throw new Error(`${name} signature mismatch at ${address}`);
    }
  }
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

const builderEntry = eim.base.add(ptr(builderEntryOffset));
verifyEntry(builderEntry, [0x55, 0x8d, 0xac, 0x24], 'SENDMSG builder');
send({event: 'hooked_builder', entry: builderEntry.toString(), module: moduleFor(builderEntry), read_only: true});
Interceptor.attach(builderEntry, {
  onEnter() {
    this.callerAddress = this.returnAddress;
    this.output = stackArgument(this.context, 0);
    this.json = stackArgument(this.context, 1);
    const at = new Date().toISOString();
    send({
      event: 'sendmsg_builder',
      phase: 'enter',
      at,
      entry: builderEntry.toString(),
      output_qbytearray: pointerValue(this.output),
      json_argument: pointerValue(this.json),
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
      backtrace: backtrace(this.context),
      fuzzy_backtrace: fuzzyBacktrace(this.context),
    });
    send({
      event: 'argument_snapshot',
      owner: 'sendmsg_builder',
      phase: 'enter',
      at,
      argument_index: 1,
      address: pointerValue(this.json),
      capture_kind: 'qjsonobject_shallow',
    }, readBytes(this.json, ARGUMENT_SNAPSHOT_SIZE));
  },
  onLeave(result) {
    sendQByteArray({
      event: 'sendmsg_builder',
      phase: 'leave',
      at: new Date().toISOString(),
      entry: builderEntry.toString(),
      result_pointer: pointerValue(result),
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
      capture_kind: 'compact_sendmsg',
    }, this.output);
  },
});

const dispatcher = eim.base.add(DISPATCHER_OFFSET);
verifyEntry(dispatcher, [0x55, 0x8d, 0xac, 0x24], 'SENDMSG dispatcher');
send({event: 'hooked_dispatcher', address: dispatcher.toString(), module: moduleFor(dispatcher), read_only: true});
Interceptor.attach(dispatcher, {
  onEnter() {
    this.callerAddress = this.returnAddress;
    this.command = stackArgument(this.context, 0);
    this.json = stackArgument(this.context, 1);
    send({
      event: 'sendmsg_dispatcher',
      phase: 'enter',
      at: new Date().toISOString(),
      this_pointer: pointerValue(this.context.ecx),
      command: this.command ? this.command.toUInt32() : null,
      json_argument: pointerValue(this.json),
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
      backtrace: backtrace(this.context),
      fuzzy_backtrace: fuzzyBacktrace(this.context),
    });
  },
  onLeave() {
    send({
      event: 'sendmsg_dispatcher',
      phase: 'leave',
      at: new Date().toISOString(),
      command: this.command ? this.command.toUInt32() : null,
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
    });
  },
});

const aesEncrypt = eim.base.add(AES_ENCRYPT_OFFSET);
verifyEntry(aesEncrypt, [0x55, 0x8b, 0xec], 'IM AES encrypt');
send({event: 'hooked_encrypt', address: aesEncrypt.toString(), module: moduleFor(aesEncrypt), read_only: true});
Interceptor.attach(aesEncrypt, {
  onEnter() {
    this.callerAddress = this.returnAddress;
    this.input = stackArgument(this.context, 0);
    this.output = stackArgument(this.context, 1);
    sendQByteArray({
      event: 'im_encrypt',
      phase: 'enter',
      at: new Date().toISOString(),
      state_pointer: pointerValue(this.context.ecx),
      output_qbytearray: pointerValue(this.output),
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
      backtrace: backtrace(this.context),
      fuzzy_backtrace: fuzzyBacktrace(this.context),
      capture_kind: 'im_plaintext',
    }, this.input);
  },
  onLeave(result) {
    sendQByteArray({
      event: 'im_encrypt',
      phase: 'leave',
      at: new Date().toISOString(),
      result: result.toInt32(),
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
      capture_kind: 'im_cipher_payload',
    }, this.output);
  },
});

const transportFrame = eim.base.add(TRANSPORT_FRAME_OFFSET);
verifyEntry(transportFrame, [0x55, 0x8d, 0xac, 0x24], 'IM transport frame');
send({event: 'hooked_transport_frame', address: transportFrame.toString(), module: moduleFor(transportFrame), read_only: true});
Interceptor.attach(transportFrame, {
  onEnter() {
    this.callerAddress = this.returnAddress;
    this.output = stackArgument(this.context, 0);
    this.selector = stackArgument(this.context, 1);
    this.input = stackArgumentAddress(this.context, 2);
    sendQByteArray({
      event: 'im_transport_frame',
      phase: 'enter',
      at: new Date().toISOString(),
      this_pointer: pointerValue(this.context.ecx),
      output_qbytearray: pointerValue(this.output),
      selector: this.selector ? this.selector.toUInt32() : null,
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
      backtrace: backtrace(this.context),
      fuzzy_backtrace: fuzzyBacktrace(this.context),
      capture_kind: 'im_frame_input',
    }, this.input);
  },
  onLeave(result) {
    sendQByteArray({
      event: 'im_transport_frame',
      phase: 'leave',
      at: new Date().toISOString(),
      selector: this.selector ? this.selector.toUInt32() : null,
      result_pointer: pointerValue(result),
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
      capture_kind: 'im_transport_frame',
    }, this.output);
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
