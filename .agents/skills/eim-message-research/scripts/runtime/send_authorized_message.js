'use strict';

const MESSAGE_SPECS = __MESSAGE_SPECS__;
const DISPATCHER_OFFSET = 0x332540;
const DISPATCH_THUNK_OFFSET = 0x30f73a;
const SENDMSG_SIZE = 0x810;
const eim = Process.getModuleByName('eIM.exe');
const common = Process.getModuleByName('eIMCommon.dll');
const qt = Process.getModuleByName('Qt5Core.dll');

if (Process.arch !== 'ia32' || Process.pointerSize !== 4) {
  throw new Error(`unsupported eIM architecture: ${Process.arch}`);
}

function findExport(module, name) {
  if (typeof module.findExportByName === 'function') return module.findExportByName(name);
  try { return module.getExportByName(name); } catch (_) { return null; }
}

function requiredExport(module, name) {
  const address = findExport(module, name);
  if (!address) throw new Error(`missing export ${name} in ${module.name}`);
  return address;
}

function verifyEntry(address, expected, name) {
  for (let index = 0; index < expected.length; index++) {
    if (address.add(index).readU8() !== expected[index]) {
      throw new Error(`${name} signature mismatch at ${address}`);
    }
  }
}

function stackArgument(context, index) {
  return context.esp.add(4 + index * Process.pointerSize).readPointer();
}

function bytesFromHex(value) {
  if (value.length % 2 !== 0) throw new Error('invalid hex byte length');
  const bytes = [];
  for (let index = 0; index < value.length; index += 2) bytes.push(parseInt(value.slice(index, index + 2), 16));
  return bytes;
}

const qByteArrayCtor = new NativeFunction(
  requiredExport(qt, '??0QByteArray@@QAE@PBDH@Z'),
  'pointer', ['pointer', 'pointer', 'int'], 'thiscall'
);
const qJsonDocumentFromJson = new NativeFunction(
  requiredExport(qt, '?fromJson@QJsonDocument@@SA?AV1@ABVQByteArray@@PAUQJsonParseError@@@Z'),
  'pointer', ['pointer', 'pointer', 'pointer'], 'mscdecl'
);
const qJsonDocumentIsObject = new NativeFunction(
  requiredExport(qt, '?isObject@QJsonDocument@@QBE_NXZ'),
  'bool', ['pointer'], 'thiscall'
);
const qJsonDocumentObject = new NativeFunction(
  requiredExport(qt, '?object@QJsonDocument@@QBE?AVQJsonObject@@XZ'),
  'pointer', ['pointer', 'pointer'], 'thiscall'
);
const sendmsgParseJson = new NativeFunction(
  requiredExport(common, '?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z'),
  'void', ['pointer', 'pointer'], 'thiscall'
);

const dispatcher = eim.base.add(DISPATCHER_OFFSET);
const dispatchThunk = eim.base.add(DISPATCH_THUNK_OFFSET);
verifyEntry(dispatcher, [0x55, 0x8d, 0xac, 0x24], 'SENDMSG dispatcher');
verifyEntry(dispatchThunk, [0x8b, 0x44, 0x24, 0x10], 'SENDMSG dispatch thunk');
const dispatchCall = new NativeFunction(dispatcher, 'void', ['pointer', 'uint', 'pointer'], 'thiscall');

function prepareJson(spec) {
  const rawBytes = bytesFromHex(spec.jsonHex);
  const raw = Memory.alloc(rawBytes.length + 1);
  raw.writeByteArray(rawBytes);
  raw.add(rawBytes.length).writeU8(0);
  const byteArray = Memory.alloc(4);
  qByteArrayCtor(byteArray, raw, rawBytes.length);
  const document = Memory.alloc(4);
  const parseError = Memory.alloc(16);
  parseError.writeByteArray(new Array(16).fill(0));
  qJsonDocumentFromJson(document, byteArray, parseError);
  if (!qJsonDocumentIsObject(document)) throw new Error(`message ${spec.index} JSON is not an object`);
  const object = Memory.alloc(4);
  qJsonDocumentObject(document, object);
  return {spec, raw, byteArray, document, object};
}

function readAscii(address, maximum) {
  const bytes = [];
  for (let index = 0; index < maximum; index++) {
    const value = address.add(index).readU8();
    if (value === 0) break;
    bytes.push(value);
  }
  return String.fromCharCode.apply(null, bytes);
}

function preflight(item) {
  const structure = Memory.alloc(SENDMSG_SIZE);
  structure.writeByteArray(new Array(SENDMSG_SIZE).fill(0));
  sendmsgParseJson(structure, item.object);
  const sender = structure.readU32();
  const messageId = structure.add(0x22).readU64().toString();
  const sessionType = structure.add(0x2a).readU8();
  const messageLength = structure.add(0x3c).readU16();
  let routeMatches = false;
  if (item.spec.expectedKind === 'personal') {
    routeMatches = sessionType === 0 && structure.add(0x0a).readU32() === item.spec.expectedRecipient;
  } else {
    routeMatches = sessionType === 1 && readAscii(structure.add(0x0e), 20) === item.spec.expectedSession;
  }
  const valid = sender === item.spec.expectedSender && messageId === item.spec.messageId &&
    messageLength === item.spec.expectedMessageLength && routeMatches;
  send({event: 'sendmsg_preflight', message_index: item.spec.index, message_id: item.spec.messageId, valid,
    sender_matches: sender === item.spec.expectedSender, message_id_matches: messageId === item.spec.messageId,
    message_length_matches: messageLength === item.spec.expectedMessageLength, route_matches: routeMatches},
    structure.readByteArray(SENDMSG_SIZE));
  if (!valid) throw new Error(`message ${item.spec.index} SENDMSG preflight mismatch`);
}

let invoking = false;
let completed = false;
const thunkFrames = new Map();

function finishAfterNativeReturn(status) {
  send({event: 'send_complete', status});
  setTimeout(() => send({event: 'safe_to_unload', status}), 5000);
}

Interceptor.attach(dispatchThunk, {
  onEnter() {
    const thread = Process.getCurrentThreadId();
    thunkFrames.set(thread, {thread, dispatcherThis: null, command: null});
    this.frameThread = thread;
  },
  onLeave() {
    const frame = thunkFrames.get(this.frameThread);
    thunkFrames.delete(this.frameThread);
    if (!frame || !frame.dispatcherThis || invoking || completed || frame.command === null || frame.command === 61) return;
    completed = true;
    invoking = true;
    send({event: 'dispatch_context_acquired', thread_id: frame.thread, source_command: frame.command});
    try {
      const prepared = MESSAGE_SPECS.map(prepareJson);
      for (const item of prepared) preflight(item);
      for (const item of prepared) {
        dispatchCall(frame.dispatcherThis, 61, item.object);
        send({event: 'authorized_dispatch_returned', message_index: item.spec.index, message_id: item.spec.messageId, command: 61});
      }
      finishAfterNativeReturn('ok');
    } catch (error) {
      send({event: 'send_failure', error: String(error)});
      finishAfterNativeReturn('error');
    } finally {
      invoking = false;
    }
  },
});

Interceptor.attach(dispatcher, {
  onEnter() {
    if (invoking || completed) return;
    const frame = thunkFrames.get(Process.getCurrentThreadId());
    if (!frame) return;
    frame.command = stackArgument(this.context, 0).toUInt32();
    if (frame.command !== 61) frame.dispatcherThis = this.context.ecx;
  },
});

send({event: 'ready', architecture: Process.arch, message_count: MESSAGE_SPECS.length,
  dispatcher_offset: `0x${DISPATCHER_OFFSET.toString(16)}`, dispatch_thunk_offset: `0x${DISPATCH_THUNK_OFFSET.toString(16)}`});
