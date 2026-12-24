'use strict';

const MESSAGE_SPEC = __MESSAGE_SPEC__;
const DISPATCHER_OFFSET = 0x359970;
const SENDMSG_SIZE = 0x810;
const eim = Process.getModuleByName('eIM.exe');
const common = Process.getModuleByName('eIMCommon.dll');
const qt = Process.getModuleByName('Qt5Core.dll');

function requiredExport(module, name) {
  const address = module.findExportByName(name);
  if (!address) throw new Error(`missing export ${name} in ${module.name}`);
  return address;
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

if (Process.arch !== 'ia32' || Process.pointerSize !== 4) {
  throw new Error(`unsupported eIM architecture: ${Process.arch}`);
}

const dispatcher = eim.base.add(DISPATCHER_OFFSET);
const expected = [0x55, 0x8d, 0xac, 0x24];
for (let index = 0; index < expected.length; index++) {
  if (dispatcher.add(index).readU8() !== expected[index]) {
    throw new Error(`8.17.010 dispatcher signature mismatch at ${dispatcher}`);
  }
}

const qByteArrayCtor = new NativeFunction(
  requiredExport(qt, '??0QByteArray@@QAE@PBDH@Z'), 'pointer', ['pointer', 'pointer', 'int'], 'thiscall'
);
const qJsonDocumentFromJson = new NativeFunction(
  requiredExport(qt, '?fromJson@QJsonDocument@@SA?AV1@ABVQByteArray@@PAUQJsonParseError@@@Z'),
  'pointer', ['pointer', 'pointer', 'pointer'], 'mscdecl'
);
const qJsonDocumentIsObject = new NativeFunction(
  requiredExport(qt, '?isObject@QJsonDocument@@QBE_NXZ'), 'bool', ['pointer'], 'thiscall'
);
const qJsonDocumentObject = new NativeFunction(
  requiredExport(qt, '?object@QJsonDocument@@QBE?AVQJsonObject@@XZ'),
  'pointer', ['pointer', 'pointer'], 'thiscall'
);
const sendmsgParseJson = new NativeFunction(
  requiredExport(common, '?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z'),
  'void', ['pointer', 'pointer'], 'thiscall'
);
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
  if (!qJsonDocumentIsObject(document)) throw new Error('message JSON is not an object');
  const object = Memory.alloc(4);
  qJsonDocumentObject(document, object);
  return {raw, byteArray, document, object};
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
  const routeMatches = MESSAGE_SPEC.expectedKind === 'personal'
    ? sessionType === 0 && structure.add(0x0a).readU32() === MESSAGE_SPEC.expectedRecipient
    : sessionType === 1 && readAscii(structure.add(0x0e), 20) === MESSAGE_SPEC.expectedSession;
  const valid = sender === MESSAGE_SPEC.expectedSender && messageId === MESSAGE_SPEC.messageId &&
    messageLength === MESSAGE_SPEC.expectedMessageLength && routeMatches;
  send({event: 'sendmsg_preflight', message_id: MESSAGE_SPEC.messageId, valid,
    sender_matches: sender === MESSAGE_SPEC.expectedSender, message_id_matches: messageId === MESSAGE_SPEC.messageId,
    message_length_matches: messageLength === MESSAGE_SPEC.expectedMessageLength, route_matches: routeMatches},
    structure.readByteArray(SENDMSG_SIZE));
  if (!valid) throw new Error('SENDMSG preflight mismatch');
  return structure;
}

let completed = false;
Interceptor.attach(dispatcher, {
  onEnter() {
    this.compatibilityCommand = stackArgument(this.context, 0).toUInt32();
    this.compatibilityDispatcherThis = this.context.ecx;
    this.compatibilityThreadId = Process.getCurrentThreadId();
  },
  onLeave() {
    if (completed || this.compatibilityCommand === undefined || this.compatibilityCommand === 61) return;
    completed = true;
    send({event: 'dispatch_context_acquired', command: this.compatibilityCommand, thread_id: this.compatibilityThreadId,
      dispatcher_this: this.compatibilityDispatcherThis.toString(), offset: `0x${DISPATCHER_OFFSET.toString(16)}`});
    try {
      const item = prepareJson(MESSAGE_SPEC);
      const structure = preflight(item);
      dispatchCall(this.compatibilityDispatcherThis, 61, item.object);
      send({event: 'authorized_dispatch_returned', message_id: MESSAGE_SPEC.messageId, command: 61});
      send({event: 'dispatch_structure_verified', sender_id: structure.readU32()});
      setTimeout(() => send({event: 'safe_to_unload', status: 'ok'}), 5000);
    } catch (error) {
      send({event: 'send_failure', error: String(error)});
      setTimeout(() => send({event: 'safe_to_unload', status: 'error'}), 250);
    }
  },
});

send({event: 'ready', version: '8.17.010', dispatcher_offset: `0x${DISPATCHER_OFFSET.toString(16)}`});
