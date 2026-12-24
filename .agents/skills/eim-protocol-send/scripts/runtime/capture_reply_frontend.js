'use strict';

// Read-only observer: captures existing calls, never dispatches a message.
if (Process.arch !== 'ia32' || Process.pointerSize !== 4) throw new Error('Expected x86 eIM');
const qt = Process.getModuleByName('Qt5Core.dll');
const common = Process.getModuleByName('eIMCommon.dll');
const eim = Process.getModuleByName('eIM.exe');
let sequence = 0;

function required(module, name) {
  const result = module.findExportByName(name);
  if (!result) throw new Error(`Missing ${module.name}!${name}`);
  return result;
}
const documentFromObject = new NativeFunction(required(qt, '??0QJsonDocument@@QAE@ABVQJsonObject@@@Z'),
  'pointer', ['pointer', 'pointer'], 'thiscall');
const documentToJson = new NativeFunction(required(qt, '?toJson@QJsonDocument@@QBE?AVQByteArray@@W4JsonFormat@1@@Z'),
  'pointer', ['pointer', 'pointer', 'int'], 'thiscall');
const documentDestroy = new NativeFunction(required(qt, '??1QJsonDocument@@QAE@XZ'),
  'void', ['pointer'], 'thiscall');
const arrayDestroy = new NativeFunction(required(qt, '??1QByteArray@@QAE@XZ'),
  'void', ['pointer'], 'thiscall');

function addressInfo(address) {
  const module = Process.findModuleByAddress(address);
  return {address: address.toString(), module: module ? module.name : null,
    offset: module ? address.sub(module.base).toString() : null};
}
function trace(context) {
  const result = {};
  for (const [name, mode] of [['frames', Backtracer.ACCURATE], ['fuzzy_frames', Backtracer.FUZZY]]) {
    try { result[name] = Thread.backtrace(context, mode).map(addressInfo); }
    catch (error) { result[name] = []; result[`${name}_missing`] = String(error); }
  }
  try { result.stack_hex = hex(context.esp.readByteArray(0x400)); }
  catch (error) { result.stack_missing = String(error); }
  return result;
}
function hex(buffer) {
  return Array.from(new Uint8Array(buffer)).map(value => value.toString(16).padStart(2, '0')).join('');
}
function jsonSnapshot(object) {
  const document = Memory.alloc(8);
  const array = Memory.alloc(8);
  document.writeByteArray(new Array(8).fill(0));
  array.writeByteArray(new Array(8).fill(0));
  let documentReady = false;
  let arrayReady = false;
  try {
    documentFromObject(document, object);
    documentReady = true;
    documentToJson(document, array, 0);
    arrayReady = true;
    const data = array.readPointer();
    const length = data.add(4).readS32();
    const offset = data.add(12).readS32();
    if (length < 0 || length > 1024 * 1024 || offset < 0 || offset > 1024 * 1024) {
      return {missing: 'QByteArray layout outside validated bounds', length, offset};
    }
    const bytes = data.add(offset).readByteArray(length);
    const text = data.add(offset).readUtf8String(length);
    let parsed = null;
    try { parsed = JSON.parse(text); } catch (_) {}
    return {length, text, parsed, hex: hex(bytes)};
  } catch (error) {
    return {missing: String(error)};
  } finally {
    if (arrayReady) arrayDestroy(array);
    if (documentReady) documentDestroy(document);
  }
}
function emit(record, binary) {
  send({at: new Date().toISOString(), thread_id: Process.getCurrentThreadId(), ...record}, binary);
}
function stack(context, index) {
  return context.esp.add(4 + index * 4).readPointer();
}

// Entries and x86 arguments established from this running client's code and
// function-name references in reply-frontend-20261208-122957-166cae61.
// Validate all private entries before installing any observer.
const localEntries = [
  {name: 'DataAccess::slot_toGetData', offset: 0x224580, signature: [0x55, 0x8b, 0xec, 0x6a, 0xff, 0x68]},
  {name: 'eIMDBTaskIM::CmdSendMsg', offset: 0x7f2450, signature: [0x55, 0x8d, 0x6c, 0x24, 0x98, 0x83, 0xec, 0x68]},
  {name: 'MsgsDisplay::addMsgInfo', offset: 0x5a66b0, signature: [0x55, 0x8b, 0xec, 0x6a, 0xff, 0x68]},
];
for (const entry of localEntries) {
  entry.address = eim.base.add(entry.offset);
  for (let i = 0; i < entry.signature.length; i++) {
    if (entry.address.add(i).readU8() !== entry.signature[i]) {
      throw new Error(`${entry.name} signature mismatch at ${entry.address}`);
    }
  }
}
Interceptor.attach(localEntries[0].address, {
  onEnter() {
    try {
      emit({event: 'data_access_request', operation: stack(this.context, 0).readS32(),
        native_this: this.context.ecx.toString(), json: jsonSnapshot(stack(this.context, 1)),
        caller: addressInfo(this.returnAddress), backtrace: trace(this.context)});
    } catch (error) {
      emit({event: 'capture_missing', field: 'data_access_request', detail: String(error)});
    }
  },
});
Interceptor.attach(localEntries[1].address, {
  onEnter() {
    this.localCallId = ++sequence;
    try {
      this.resultObject = stack(this.context, 0);
      emit({event: 'local_send_request', call_id: this.localCallId,
        command: stack(this.context, 1).readS32(), native_this: this.context.ecx.toString(),
        json: jsonSnapshot(stack(this.context, 2)), caller: addressInfo(this.returnAddress),
        backtrace: trace(this.context)});
    } catch (error) {
      emit({event: 'capture_missing', field: 'local_send_request', detail: String(error)});
    }
  },
  onLeave() {
    if (this.resultObject) emit({event: 'local_send_result', call_id: this.localCallId,
      json: jsonSnapshot(this.resultObject)});
  },
});
Interceptor.attach(localEntries[2].address, {
  onEnter() {
    try {
      const record = stack(this.context, 0);
      emit({event: 'local_display', native_this: this.context.ecx.toString(),
        message_id: record.add(0x18).readU64().toString(),
        record_prefix_hex: hex(record.readByteArray(0x78)),
        missing: ['AddOneMsg referenced objects and remaining layout not established'],
        caller: addressInfo(this.returnAddress), backtrace: trace(this.context)});
    } catch (error) {
      emit({event: 'capture_missing', field: 'local_display', detail: String(error)});
    }
  },
});

// Verified against this client's exported QMessageLogger constructor:
// QMessageLogContext = version, line, file*, function*, category* (x86).
// Observe existing local display/database logs before the SENDMSG boundary.
const logAddress = required(qt, '?qt_message_output@@YAXW4QtMsgType@@ABVQMessageLogContext@@ABVQString@@@Z');
const frontendLogFunctions = /MsgsDisplay::addMsgInfo|SingleMsgWidget::parseMsgJson|eIMDBTaskIM::CmdSendMsg|eIMSendWorker::buildSendMsgReq/;
Interceptor.attach(logAddress, {
  onEnter(args) {
    let functionName = null;
    try {
      const context = args[1];
      const functionPointer = context.add(12).readPointer();
      if (functionPointer.isNull()) return;
      functionName = functionPointer.readUtf8String();
      if (!frontendLogFunctions.test(functionName)) return;
      const data = args[2].readPointer();
      const length = data.add(4).readS32();
      const offset = data.add(12).readS32();
      const message = length >= 0 && length <= 1024 * 1024 && offset >= 0 && offset <= 1024 * 1024
        ? {text: data.add(offset).readUtf16String(length), length}
        : {missing: 'QString layout outside validated bounds', length, offset};
      emit({event: 'frontend_log', function: functionName, line: context.add(4).readS32(),
        file: context.add(8).readPointer().readUtf8String(), severity: args[0].toInt32(),
        message, caller: addressInfo(this.returnAddress), backtrace: trace(this.context)});
    } catch (error) {
      emit({event: 'capture_missing', field: 'frontend_log', function: functionName, detail: String(error)});
    }
  },
});

const parseAddress = required(common, '?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z');
Interceptor.attach(parseAddress, {
  onEnter() {
    this.callId = ++sequence;
    this.structure = this.context.ecx;
    emit({event: 'sendmsg_json', call_id: this.callId, phase: 'enter',
      json: jsonSnapshot(stack(this.context, 0)), caller: addressInfo(this.returnAddress),
      backtrace: trace(this.context)});
  },
  onLeave() {
    try {
      const length = this.structure.add(0x3c).readU16();
      const decoded = {
        sender_id: String(this.structure.readU32()),
        sender_role_type: this.structure.add(4).readU8(),
        sender_role_id: String(this.structure.add(5).readU32()),
        receiver_id: String(this.structure.add(0x0a).readU32()),
        session_id_hex: hex(this.structure.add(0x0e).readByteArray(20)),
        message_id: this.structure.add(0x22).readU64().toString(),
        session_type: this.structure.add(0x2a).readU8(),
        message_type: this.structure.add(0x2b).readU8(),
        send_time: this.structure.add(0x36).readU32(), message_length: length,
      };
      emit({event: 'sendmsg_structure', call_id: this.callId, phase: 'leave', decoded,
        caller: addressInfo(this.returnAddress), backtrace: trace(this.context)}, this.structure.readByteArray(0x810));
    } catch (error) {
      emit({event: 'capture_missing', call_id: this.callId, field: 'SENDMSG', detail: String(error)});
    }
  },
});

// The running bot already intercepts its private dispatcher. Observe the shared
// exported SENDMSG boundary without assuming unpatched private entry bytes.
emit({event: 'capture_ready', read_only: true,
  hooks: ['SENDMSG::ParseJson', 'qt_message_output:frontend', ...localEntries.map(entry => entry.name)],
  pid: Process.id, executable: eim.path});
