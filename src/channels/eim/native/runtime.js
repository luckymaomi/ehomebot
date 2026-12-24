'use strict';

// This file is concatenated with listener.js and loaded as one Frida script.
// RPC only queues work. The selected version adapter captures the client
// thread and dispatcher at its verified return boundary. Later requests wake
// that thread with WM_NULL and dispatch through the same boundary.
const RUNTIME_VERSION_ADAPTER = __EIM_VERSION_ADAPTER__;
const RUNTIME_DISPATCHER_OFFSET = RUNTIME_VERSION_ADAPTER.dispatcher_offset;
const RUNTIME_DISPATCH_THUNK_OFFSET = RUNTIME_VERSION_ADAPTER.dispatch_thunk_offset;
const RUNTIME_SENDMSG_SIZE = 0x810;
const runtimeEim = Process.getModuleByName('eIM.exe');
const runtimeCommon = Process.getModuleByName('eIMCommon.dll');
const runtimeQt = Process.getModuleByName('Qt5Core.dll');
const runtimeUser32 = Process.getModuleByName('user32.dll');

if (Process.arch !== 'ia32' || Process.pointerSize !== 4) {
  throw new Error(`unsupported eIM architecture: ${Process.arch}`);
}

function runtimeFindExport(module, name) {
  if (typeof module.findExportByName === 'function') return module.findExportByName(name);
  try { return module.getExportByName(name); } catch (_) { return null; }
}

function runtimeRequiredExport(module, name) {
  const address = runtimeFindExport(module, name);
  if (!address) throw new Error(`missing export ${name} in ${module.name}`);
  return address;
}

function runtimeVerifyEntry(address, expected, name) {
  for (let index = 0; index < expected.length; index++) {
    if (address.add(index).readU8() !== expected[index]) {
      throw new Error(`${name} signature mismatch at ${address}`);
    }
  }
}

function runtimeStackArgument(context, index) {
  return context.esp.add(4 + index * Process.pointerSize).readPointer();
}

function runtimeBytesFromHex(value) {
  if (typeof value !== 'string' || value.length === 0 || value.length % 2 !== 0) {
    throw new Error('invalid hex byte length');
  }
  const bytes = [];
  for (let index = 0; index < value.length; index += 2) {
    const byte = parseInt(value.slice(index, index + 2), 16);
    if (Number.isNaN(byte)) throw new Error('invalid hex byte');
    bytes.push(byte);
  }
  return bytes;
}

const runtimeQByteArrayCtor = new NativeFunction(
  runtimeRequiredExport(runtimeQt, '??0QByteArray@@QAE@PBDH@Z'),
  'pointer', ['pointer', 'pointer', 'int'], 'thiscall'
);
const runtimeQJsonDocumentFromJson = new NativeFunction(
  runtimeRequiredExport(runtimeQt, '?fromJson@QJsonDocument@@SA?AV1@ABVQByteArray@@PAUQJsonParseError@@@Z'),
  'pointer', ['pointer', 'pointer', 'pointer'], 'mscdecl'
);
const runtimeQJsonDocumentIsObject = new NativeFunction(
  runtimeRequiredExport(runtimeQt, '?isObject@QJsonDocument@@QBE_NXZ'),
  'bool', ['pointer'], 'thiscall'
);
const runtimeQJsonDocumentObject = new NativeFunction(
  runtimeRequiredExport(runtimeQt, '?object@QJsonDocument@@QBE?AVQJsonObject@@XZ'),
  'pointer', ['pointer', 'pointer'], 'thiscall'
);
const runtimeSendmsgParseJsonAddress = runtimeRequiredExport(
  runtimeCommon,
  '?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z'
);
const runtimeSendmsgParseJson = new NativeFunction(
  runtimeSendmsgParseJsonAddress,
  'void', ['pointer', 'pointer'], 'thiscall'
);

const runtimeDispatcher = runtimeEim.base.add(RUNTIME_DISPATCHER_OFFSET);
runtimeVerifyEntry(runtimeDispatcher, RUNTIME_VERSION_ADAPTER.dispatcher_signature, 'SENDMSG dispatcher');
let runtimeDispatchThunk = null;
if (RUNTIME_VERSION_ADAPTER.dispatch_boundary === 'thunk_return') {
  if (RUNTIME_DISPATCH_THUNK_OFFSET === null || !RUNTIME_VERSION_ADAPTER.dispatch_thunk_signature.length) {
    throw new Error(`incomplete thunk adapter for eIM ${RUNTIME_VERSION_ADAPTER.client_version}`);
  }
  runtimeDispatchThunk = runtimeEim.base.add(RUNTIME_DISPATCH_THUNK_OFFSET);
  runtimeVerifyEntry(runtimeDispatchThunk, RUNTIME_VERSION_ADAPTER.dispatch_thunk_signature, 'SENDMSG dispatch thunk');
} else if (RUNTIME_VERSION_ADAPTER.dispatch_boundary !== 'dispatcher_return') {
  throw new Error(`unsupported dispatch boundary for eIM ${RUNTIME_VERSION_ADAPTER.client_version}`);
}
const runtimeDispatchCall = new NativeFunction(
  runtimeDispatcher,
  'void',
  ['pointer', 'uint', 'pointer'],
  'thiscall'
);
const runtimePostThreadMessage = new NativeFunction(
  runtimeRequiredExport(runtimeUser32, 'PostThreadMessageW'),
  'bool',
  ['uint', 'uint', 'pointer', 'pointer'],
  'stdcall'
);

function runtimePrepare(spec) {
  const rawBytes = runtimeBytesFromHex(spec.jsonHex);
  const raw = Memory.alloc(rawBytes.length + 1);
  raw.writeByteArray(rawBytes);
  raw.add(rawBytes.length).writeU8(0);
  const byteArray = Memory.alloc(4);
  runtimeQByteArrayCtor(byteArray, raw, rawBytes.length);
  const document = Memory.alloc(4);
  const parseError = Memory.alloc(16);
  parseError.writeByteArray(new Array(16).fill(0));
  runtimeQJsonDocumentFromJson(document, byteArray, parseError);
  if (!runtimeQJsonDocumentIsObject(document)) {
    throw new Error(`message ${spec.messageId} JSON is not an object`);
  }
  const object = Memory.alloc(4);
  runtimeQJsonDocumentObject(document, object);
  return {spec, raw, byteArray, document, parseError, object};
}

function runtimeReadAscii(address, maximum) {
  const bytes = [];
  for (let index = 0; index < maximum; index++) {
    const value = address.add(index).readU8();
    if (value === 0) break;
    bytes.push(value);
  }
  return String.fromCharCode.apply(null, bytes);
}

function runtimePreflight(item) {
  const structure = Memory.alloc(RUNTIME_SENDMSG_SIZE);
  structure.writeByteArray(new Array(RUNTIME_SENDMSG_SIZE).fill(0));
  suppressOutboundObservation = true;
  try {
    runtimeSendmsgParseJson(structure, item.object);
  } finally {
    suppressOutboundObservation = false;
  }
  const sender = structure.readU32();
  const messageId = structure.add(0x22).readU64().toString();
  const sessionType = structure.add(0x2a).readU8();
  const messageLength = structure.add(0x3c).readU16();
  let routeMatches = false;
  if (item.spec.expectedKind === 'personal') {
    routeMatches = sessionType === 0 &&
      structure.add(0x0a).readU32() === item.spec.expectedRecipient;
  } else {
    routeMatches = sessionType === 1 &&
      runtimeReadAscii(structure.add(0x0e), 20) === item.spec.expectedSession;
  }
  const valid = sender === item.spec.expectedSender &&
    messageId === item.spec.messageId &&
    messageLength === item.spec.expectedMessageLength && routeMatches;
  send({
    event: 'sendmsg_preflight',
    request_id: item.spec.requestId,
    message_id: item.spec.messageId,
    valid,
    sender_matches: sender === item.spec.expectedSender,
    message_id_matches: messageId === item.spec.messageId,
    message_length_matches: messageLength === item.spec.expectedMessageLength,
    route_matches: routeMatches,
  });
  if (!valid) throw new Error(`message ${item.spec.messageId} SENDMSG preflight mismatch`);
  return structure;
}

function runtimeValidateSpec(spec) {
  if (!spec || typeof spec !== 'object') throw new Error('send spec must be an object');
  if (typeof spec.requestId !== 'string' || !/^[0-9a-f]{32}$/.test(spec.requestId)) {
    throw new Error('invalid request id');
  }
  if (typeof spec.messageId !== 'string' || !/^\d+$/.test(spec.messageId)) {
    throw new Error('invalid message id');
  }
  if (spec.expectedKind !== 'personal' && spec.expectedKind !== 'group') {
    throw new Error('invalid conversation kind');
  }
  runtimeBytesFromHex(spec.jsonHex);
}

let runtimeInvoking = false;
let runtimeStopped = false;
let runtimeWakePending = false;
let runtimeDispatchContext = null;
let runtimeContextReadySent = false;
const runtimeThunkFrames = new Map();
const runtimeQueue = [];
const runtimeQueuedIds = new Set();
const runtimePrepared = new Map();

function runtimeDrain(context, source) {
  if (
    runtimeStopped || runtimeInvoking || runtimeQueue.length === 0 ||
    !context || !context.dispatcherThis
  ) return;
  const spec = runtimeQueue.shift();
  runtimeQueuedIds.delete(spec.requestId);
  runtimeInvoking = true;
  let dispatchStarted = false;
  try {
    send({
      event: 'dispatch_context_acquired',
      request_id: spec.requestId,
      message_id: spec.messageId,
      thread_id: context.thread,
      source,
    });
    const prepared = runtimePrepare(spec);
    const verifiedStructure = runtimePreflight(prepared);
    runtimePrepared.set(spec.requestId, prepared);
    dispatchStarted = true;
    runtimeDispatchCall(context.dispatcherThis, 61, prepared.object);
    try {
      const outbound = readOutbound(verifiedStructure, runtimeSendmsgParseJsonAddress);
      if (outbound) {
        outbound.source = 'resident_command61_verified_dispatch';
        outbound.request_id = spec.requestId;
        send(outbound);
      }
    } catch (error) {
      send({
        event: 'diagnostic',
        source: 'resident_command61_outbound_projection',
        request_id: spec.requestId,
        message_id: spec.messageId,
        error: String(error),
      });
    }
    send({
      event: 'send_dispatched',
      request_id: spec.requestId,
      message_id: spec.messageId,
      command: 61,
      thread_id: context.thread,
      source,
    });
  } catch (error) {
    runtimePrepared.delete(spec.requestId);
    send({
      event: 'send_failure',
      request_id: spec.requestId,
      message_id: spec.messageId,
      dispatch_started: dispatchStarted,
      error: String(error),
    });
  } finally {
    runtimeInvoking = false;
  }
  if (runtimeQueue.length > 0) runtimeWake();
}

function runtimeWake() {
  if (
    runtimeStopped || runtimeWakePending || runtimeQueue.length === 0 ||
    !runtimeDispatchContext
  ) return;
  runtimeWakePending = true;
  const posted = runtimePostThreadMessage(
    runtimeDispatchContext.thread,
    0,
    ptr(0),
    ptr(0)
  );
  if (!posted) {
    runtimeWakePending = false;
    send({
      event: 'diagnostic',
      source: 'resident_dispatch_wake',
      error: 'PostThreadMessageW(WM_NULL) failed; waiting for natural thunk',
      thread_id: runtimeDispatchContext.thread,
    });
  }
}

function runtimeInstallPumpHook(name) {
  const address = runtimeFindExport(runtimeUser32, name);
  if (!address) return false;
  Interceptor.attach(address, {
    onEnter(args) {
      this.message = args[0];
      this.thread = Process.getCurrentThreadId();
    },
    onLeave(result) {
      if (
        !runtimeWakePending || result.toInt32() <= 0 ||
        !runtimeDispatchContext || this.thread !== runtimeDispatchContext.thread ||
        !this.message || this.message.isNull()
      ) return;
      try {
        if (this.message.add(Process.pointerSize).readU32() !== 0) return;
        runtimeWakePending = false;
        runtimeDrain(runtimeDispatchContext, `${name}:WM_NULL`);
      } catch (error) {
        runtimeWakePending = false;
        send({event: 'diagnostic', source: name, error: String(error)});
      }
    },
  });
  return true;
}

const runtimePumpHooks = [
  'PeekMessageW',
  'PeekMessageA',
  'GetMessageW',
  'GetMessageA',
].filter(runtimeInstallPumpHook);

if (runtimeDispatchThunk) {
  Interceptor.attach(runtimeDispatchThunk, {
    onEnter() {
      const thread = Process.getCurrentThreadId();
      runtimeThunkFrames.set(thread, {thread, dispatcherThis: null, command: null});
      this.runtimeFrameThread = thread;
    },
    onLeave() {
      const frame = runtimeThunkFrames.get(this.runtimeFrameThread);
      runtimeThunkFrames.delete(this.runtimeFrameThread);
      if (
        runtimeStopped || runtimeInvoking ||
        !frame || !frame.dispatcherThis || frame.command === null || frame.command === 61
      ) return;
      runtimeDispatchContext = {
        thread: frame.thread,
        dispatcherThis: frame.dispatcherThis,
      };
      if (!runtimeContextReadySent) {
        runtimeContextReadySent = true;
        send({
          event: 'dispatch_context_ready',
          thread_id: frame.thread,
          source_command: frame.command,
        });
      }
      runtimeWakePending = false;
      runtimeDrain(runtimeDispatchContext, 'natural_dispatch_thunk');
    },
  });
}

Interceptor.attach(runtimeDispatcher, {
  onEnter() {
    if (runtimeInvoking || runtimeStopped) return;
    if (RUNTIME_VERSION_ADAPTER.dispatch_boundary === 'dispatcher_return') {
      this.runtimeCommand = runtimeStackArgument(this.context, 0).toUInt32();
      this.runtimeDispatcherThis = this.context.ecx;
      this.runtimeDispatcherThread = Process.getCurrentThreadId();
      return;
    }
    const frame = runtimeThunkFrames.get(Process.getCurrentThreadId());
    if (!frame) return;
    frame.command = runtimeStackArgument(this.context, 0).toUInt32();
    if (frame.command !== 61) frame.dispatcherThis = this.context.ecx;
  },
  onLeave() {
    if (RUNTIME_VERSION_ADAPTER.dispatch_boundary !== 'dispatcher_return') return;
    if (
      runtimeStopped || runtimeInvoking || this.runtimeCommand === undefined ||
      this.runtimeCommand === 61 || !this.runtimeDispatcherThis || this.runtimeDispatcherThis.isNull()
    ) return;
    runtimeDispatchContext = {
      thread: this.runtimeDispatcherThread,
      dispatcherThis: this.runtimeDispatcherThis,
    };
    if (!runtimeContextReadySent) {
      runtimeContextReadySent = true;
      send({
        event: 'dispatch_context_ready',
        thread_id: this.runtimeDispatcherThread,
        source_command: this.runtimeCommand,
      });
    }
    runtimeWakePending = false;
    runtimeDrain(runtimeDispatchContext, 'natural_dispatch_return');
  },
});

rpc.exports = {
  enqueue(spec) {
    if (runtimeStopped) throw new Error('resident transport is stopped');
    runtimeValidateSpec(spec);
    if (runtimeQueuedIds.has(spec.requestId) || runtimePrepared.has(spec.requestId)) {
      throw new Error('duplicate request id');
    }
    runtimeQueue.push(spec);
    runtimeQueuedIds.add(spec.requestId);
    runtimeWake();
    return 'queued';
  },
  cancel(requestId) {
    const index = runtimeQueue.findIndex((item) => item.requestId === requestId);
    if (index < 0) return 'not_queued';
    runtimeQueue.splice(index, 1);
    runtimeQueuedIds.delete(requestId);
    return 'cancelled';
  },
  release(requestId) {
    return runtimePrepared.delete(requestId) ? 'released' : 'not_retained';
  },
  stop() {
    runtimeStopped = true;
    runtimeQueue.splice(0, runtimeQueue.length);
    runtimeQueuedIds.clear();
    runtimePrepared.clear();
    runtimeWakePending = false;
    return 'stopped';
  },
};

send({
  event: 'transport_ready',
  client_version: RUNTIME_VERSION_ADAPTER.client_version,
  dispatch_boundary: RUNTIME_VERSION_ADAPTER.dispatch_boundary,
  architecture: Process.arch,
  dispatcher_offset: `0x${RUNTIME_DISPATCHER_OFFSET.toString(16)}`,
  dispatch_thunk_offset: RUNTIME_DISPATCH_THUNK_OFFSET === null
    ? null
    : `0x${RUNTIME_DISPATCH_THUNK_OFFSET.toString(16)}`,
  pump_hooks: runtimePumpHooks,
  invocation: 'cached_dispatcher_on_original_message_pump_thread',
});
