'use strict';

// Read-only observer. It leaves MSGNOTICE arguments, memory, return values,
// and the client control flow untouched.
const STRUCT_SIZE = 0x758;
const BODY_OFFSET = 0x4f;
const BODY_CAPACITY = 0x708;
const BODY_LENGTH_OFFSET = 0x45;
const SESSION_TYPE_OFFSET = 0x2e;
const MESSAGE_ID_OFFSET = 0x26;
const SENDER_ID_OFFSET = 0x00;
const RECEIVER_ID_OFFSET = 0x04;
const SENDER_ROLE_TYPE_OFFSET = 0x08;
const SENDER_ROLE_ID_OFFSET = 0x09;
const RECEIVER_ROLE_TYPE_OFFSET = 0x0d;
const RECEIVER_ROLE_ID_OFFSET = 0x0e;
const SESSION_ID_OFFSET = 0x12;
const SENDMSG_STRUCT_SIZE = 0x810;
const SENDMSG_BODY_OFFSET = 0x3e;
const SENDMSG_BODY_CAPACITY = 0x708;
const SENDMSG_BODY_LENGTH_OFFSET = 0x3c;
const SENDMSG_SESSION_TYPE_OFFSET = 0x2a;
const SENDMSG_MESSAGE_ID_OFFSET = 0x22;
const SENDMSG_SENDER_ID_OFFSET = 0x00;
const SENDMSG_RECEIVER_ID_OFFSET = 0x0a;
const SENDMSG_SESSION_ID_OFFSET = 0x0e;
const MAX_SEEN_IDS = 100000;

const seenMessageIds = new Set();
const seenOrder = [];
let inboundHookInstalled = false;
let outboundHookInstalled = false;
let readySent = false;
let suppressOutboundObservation = false;

function pointerValue(pointer) {
  return pointer && !pointer.isNull() ? pointer.toString() : null;
}

function moduleFor(address) {
  try {
    const module = Process.findModuleByAddress(address);
    if (!module) return null;
    return {
      name: module.name,
      base: module.base.toString(),
      offset: address.sub(module.base).toString(),
    };
  } catch (_) {
    return null;
  }
}

function findExport(module, name) {
  try {
    if (typeof module.findExportByName === 'function') {
      const address = module.findExportByName(name);
      if (address) return address;
    }
    if (typeof module.getExportByName === 'function') {
      try { return module.getExportByName(name); } catch (_) {}
    }
  } catch (_) {}
  return null;
}

function findMsgNoticeNtoh(module) {
  const known = findExport(module, '?ntoh@MSGNOTICE@@QAEXXZ');
  if (known) return known;
  try {
    for (const item of module.enumerateExports()) {
      if (item.type === 'function' && /ntoh@MSGNOTICE/.test(item.name)) return item.address;
    }
  } catch (_) {}
  return null;
}

function findSendMsgParseJson(module) {
  const known = findExport(module, '?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z');
  if (known) return known;
  try {
    for (const item of module.enumerateExports()) {
      if (item.type === 'function' && /ParseJson@SENDMSG/.test(item.name)) return item.address;
    }
  } catch (_) {}
  return null;
}

function installExistingModules() {
  try {
    let modules = null;
    if (typeof Process.enumerateModulesSync === 'function') {
      modules = Process.enumerateModulesSync();
    } else if (typeof Process.enumerateModules === 'function') {
      modules = Process.enumerateModules();
    }
    if (!modules) {
      send({event: 'diagnostic', source: 'module_enumeration', error: 'Frida 未提供模块枚举 API'});
      return;
    }
    if (typeof modules.then === 'function') {
      modules.then((items) => items.forEach(install)).catch((error) => {
        send({event: 'diagnostic', source: 'module_enumeration', error: String(error)});
      });
      return;
    }
    modules.forEach(install);
  } catch (error) {
    send({event: 'diagnostic', source: 'module_enumeration', error: String(error)});
  }
}

function readBytes(pointer, size) {
  try {
    if (!pointer || pointer.isNull() || size < 0) return null;
    if (size === 0) return new Uint8Array(0);
    return new Uint8Array(pointer.readByteArray(size));
  } catch (_) {
    return null;
  }
}

function readU8(pointer, offset) {
  return pointer.add(offset).readU8();
}

function readU16(pointer, offset) {
  return pointer.add(offset).readU16();
}

function readU32(pointer, offset) {
  return pointer.add(offset).readU32();
}

function readU64String(pointer, offset) {
  return pointer.add(offset).readU64().toString();
}

function hex(bytes) {
  let result = '';
  for (const value of bytes) result += value.toString(16).padStart(2, '0');
  return result;
}

function decodeUtf8(bytes) {
  const replacement = String.fromCharCode(0xfffd);
  const result = [];
  for (let index = 0; index < bytes.length;) {
    const first = bytes[index++];
    if (first < 0x80) {
      result.push(String.fromCharCode(first));
      continue;
    }
    let needed = 0;
    let codePoint = 0;
    if (first >= 0xc2 && first <= 0xdf) {
      needed = 1;
      codePoint = first & 0x1f;
    } else if (first >= 0xe0 && first <= 0xef) {
      needed = 2;
      codePoint = first & 0x0f;
    } else if (first >= 0xf0 && first <= 0xf4) {
      needed = 3;
      codePoint = first & 0x07;
    } else {
      result.push(replacement);
      continue;
    }
    if (index + needed > bytes.length) {
      result.push(replacement);
      break;
    }
    let valid = true;
    for (let count = 0; count < needed; count++) {
      const next = bytes[index + count];
      if ((next & 0xc0) !== 0x80) {
        valid = false;
        break;
      }
      codePoint = (codePoint << 6) | (next & 0x3f);
    }
    if (!valid) {
      result.push(replacement);
      continue;
    }
    index += needed;
    if (
      (needed === 1 && codePoint < 0x80) ||
      (needed === 2 && codePoint < 0x800) ||
      (needed === 3 && codePoint < 0x10000) ||
      codePoint > 0x10ffff ||
      (codePoint >= 0xd800 && codePoint <= 0xdfff)
    ) {
      result.push(replacement);
      continue;
    }
    result.push(String.fromCodePoint(codePoint));
  }
  return result.join('');
}

function trimFixedText(bytes) {
  let end = bytes.length;
  while (end > 0 && (bytes[end - 1] === 0 || bytes[end - 1] === 0x20)) end -= 1;
  return bytes.slice(0, end);
}

function trimNul(bytes) {
  let end = bytes.length;
  while (end > 0 && bytes[end - 1] === 0) end -= 1;
  return bytes.slice(0, end);
}

function fixedText(pointer, offset, size) {
  const bytes = readBytes(pointer.add(offset), size);
  if (!bytes) throw new Error(`无法读取固定字段 offset=0x${offset.toString(16)}`);
  const trimmed = trimFixedText(bytes);
  if (trimmed.length === 0) return '';
  const text = decodeUtf8(trimmed);
  return /\ufffd/.test(text) ? `hex:${hex(trimmed)}` : text;
}

function bodyValue(pointer, declaredLength, offset = BODY_OFFSET, capacity = BODY_CAPACITY) {
  const length = Math.min(declaredLength, capacity);
  const bytes = readBytes(pointer.add(offset), length);
  if (!bytes) throw new Error('无法读取正文缓冲区');

  // 普通文本的 aszMessage 前十字节是客户端消息子头，正文随后跟 NUL。
  let body = bytes;
  let headerStripped = false;
  if (body.length >= 10 && body.slice(0, 10).every((value) => value === 0)) {
    body = body.slice(10);
    headerStripped = true;
  }
  body = trimNul(body);
  const decoded = decodeUtf8(body);
  return {
    body: decoded,
    body_hex: hex(body),
    body_length: body.length,
    raw_message_length: bytes.length,
    raw_message_hex: hex(bytes),
    text_subheader_stripped: headerStripped,
  };
}

function sessionTypeName(value) {
  if (value === 0) return 'personal';
  if (value === 1) return 'group';
  if (value === 3) return 'mobile_personal_sync';
  if (value === 4) return 'mobile_group_sync';
  return 'unknown';
}

function confirmedSampleStatus(sessionType) {
  if (sessionType === 0) return 'confirmed_personal_sample';
  if (sessionType === 1) return 'confirmed_group_sample';
  if (sessionType === 3) return 'confirmed_mobile_personal_sync_sample';
  return 'confirmed_mobile_group_sync_sample';
}

function deduplicate(direction, messageId, fallbackKey) {
  const key = messageId !== '0' ? `${direction}:id:${messageId}` : `${direction}:fallback:${fallbackKey}`;
  if (seenMessageIds.has(key)) return false;
  seenMessageIds.add(key);
  seenOrder.push(key);
  if (seenOrder.length > MAX_SEEN_IDS) seenMessageIds.delete(seenOrder.shift());
  return true;
}

function readInbound(pointer, returnAddress) {
  if (!pointer || pointer.isNull()) throw new Error('MSGNOTICE this 指针为空');
  const structure = readBytes(pointer, STRUCT_SIZE);
  if (!structure || structure.length !== STRUCT_SIZE) throw new Error('MSGNOTICE 结构体读取失败');

  const sessionType = readU8(pointer, SESSION_TYPE_OFFSET);
  if (sessionType !== 0 && sessionType !== 1 && sessionType !== 3 && sessionType !== 4) {
    throw new Error(`未知会话类型: ${sessionType}`);
  }
  const senderId = readU32(pointer, SENDER_ID_OFFSET);
  const receiverId = readU32(pointer, RECEIVER_ID_OFFSET);
  const senderRoleId = readU32(pointer, SENDER_ROLE_ID_OFFSET);
  const receiverRoleId = readU32(pointer, RECEIVER_ROLE_ID_OFFSET);
  const messageId = readU64String(pointer, MESSAGE_ID_OFFSET);
  const messageLength = readU16(pointer, BODY_LENGTH_OFFSET);
  if (messageLength > BODY_CAPACITY) {
    throw new Error(`正文长度超出结构边界: ${messageLength} > ${BODY_CAPACITY}`);
  }
  const body = bodyValue(pointer, messageLength);
  let sessionId = '';
  let sessionIdSource = '';
  if (sessionType === 0) {
    sessionId = String(senderId);
    sessionIdSource = 'MSGNOTICE+0x00 senderID (personal sample)';
  } else if (sessionType === 3) {
    sessionId = String(receiverRoleId);
    sessionIdSource = 'MSGNOTICE+0x0e receiverRoleID (mobile personal sync sample)';
  } else {
    sessionId = fixedText(pointer, SESSION_ID_OFFSET, 20);
    sessionIdSource = sessionType === 1
      ? 'MSGNOTICE+0x12[20] (group sample)'
      : 'MSGNOTICE+0x12[20] (mobile group sync sample)';
  }
  const fallbackKey = `${sessionType}|${sessionId}|${senderId}|${messageLength}|${body.body_hex}`;
  if (!deduplicate('notice', messageId, fallbackKey)) return null;
  const at = new Date().toISOString();
  const fieldStatus = confirmedSampleStatus(sessionType);

  return {
    event: 'message_notice',
    at,
    timestamp: at,
    source: 'eIMCommon.dll!MSGNOTICE::ntoh:leave',
    session_type: sessionType,
    session_type_name: sessionTypeName(sessionType),
    field_status: {
      session_type: fieldStatus,
      session_id: fieldStatus,
      sender_id: fieldStatus,
      receiver_id: fieldStatus,
      message_id: fieldStatus,
      message_type: fieldStatus,
      body: fieldStatus,
    },
    session_id: sessionId,
    session_id_source: sessionIdSource,
    sender_id: String(senderId),
    sender_role_type: readU8(pointer, SENDER_ROLE_TYPE_OFFSET),
    sender_role_id: String(senderRoleId),
    receiver_id: String(receiverId),
    receiver_role_type: readU8(pointer, RECEIVER_ROLE_TYPE_OFFSET),
    receiver_role_id: String(receiverRoleId),
    message_id: messageId,
    message_id_valid: messageId !== '0',
    message_type: readU8(pointer, 0x33),
    message_type_status: fieldStatus,
    send_time: readU32(pointer, 0x47),
    send_time_status: fieldStatus,
    metadata_u32_candidates: {
      '0x2f': readU32(pointer, 0x2f),
      '0x37': readU32(pointer, 0x37),
      '0x47': readU32(pointer, 0x47),
      '0x4b': readU32(pointer, 0x4b),
    },
    metadata_u16_candidates: {
      '0x35': readU16(pointer, 0x35),
      '0x3b': readU16(pointer, 0x3b),
      '0x3f': readU16(pointer, 0x3f),
      '0x41': readU16(pointer, 0x41),
      '0x43': readU16(pointer, 0x43),
    },
    message_length: messageLength,
    ...body,
    structure_size: STRUCT_SIZE,
    this_pointer: pointerValue(pointer),
    return_address: pointerValue(returnAddress),
  };
}

function readOutbound(pointer, returnAddress) {
  if (!pointer || pointer.isNull()) throw new Error('SENDMSG this 指针为空');
  const structure = readBytes(pointer, SENDMSG_STRUCT_SIZE);
  if (!structure || structure.length !== SENDMSG_STRUCT_SIZE) throw new Error('SENDMSG 结构体读取失败');

  const sessionType = readU8(pointer, SENDMSG_SESSION_TYPE_OFFSET);
  if (sessionType !== 0 && sessionType !== 1) return null;
  const senderId = readU32(pointer, SENDMSG_SENDER_ID_OFFSET);
  const receiverId = readU32(pointer, SENDMSG_RECEIVER_ID_OFFSET);
  const messageId = readU64String(pointer, SENDMSG_MESSAGE_ID_OFFSET);
  const messageLength = readU16(pointer, SENDMSG_BODY_LENGTH_OFFSET);
  if (messageLength > SENDMSG_BODY_CAPACITY) {
    throw new Error(`正文长度超出结构边界: ${messageLength} > ${SENDMSG_BODY_CAPACITY}`);
  }
  const body = bodyValue(pointer, messageLength, SENDMSG_BODY_OFFSET, SENDMSG_BODY_CAPACITY);
  const sessionId = sessionType === 1
    ? fixedText(pointer, SENDMSG_SESSION_ID_OFFSET, 20)
    : String(receiverId);
  const fallbackKey = `${sessionType}|${sessionId}|${senderId}|${messageLength}|${body.body_hex}`;
  if (!deduplicate('outbound', messageId, fallbackKey)) return null;
  const at = new Date().toISOString();

  return {
    event: 'outbound_message',
    at,
    timestamp: at,
    source: 'eIMCommon.dll!SENDMSG::ParseJson:leave',
    session_type: sessionType,
    session_type_name: sessionTypeName(sessionType),
    field_status: {
      session_type: 'confirmed_sendmsg_layout',
      session_id: 'confirmed_sendmsg_layout',
      sender_id: 'confirmed_sendmsg_layout',
      receiver_id: 'confirmed_sendmsg_layout',
      message_id: 'confirmed_sendmsg_layout',
      message_type: 'confirmed_sendmsg_layout',
      body: 'confirmed_sendmsg_layout',
    },
    session_id: sessionId,
    sender_id: String(senderId),
    sender_role_type: readU8(pointer, 0x04),
    sender_role_id: String(readU32(pointer, 0x05)),
    receiver_id: String(receiverId),
    receiver_role_type: readU8(pointer, 0x09),
    message_id: messageId,
    message_id_valid: messageId !== '0',
    message_type: readU8(pointer, 0x2b),
    send_time: readU32(pointer, 0x36),
    message_length: messageLength,
    ...body,
    structure_size: SENDMSG_STRUCT_SIZE,
    this_pointer: pointerValue(pointer),
    return_address: pointerValue(returnAddress),
  };
}

function publishReady() {
  if (!readySent && inboundHookInstalled && outboundHookInstalled) {
    readySent = true;
    send({
      event: 'listener_ready',
      inbound: 'MSGNOTICE::ntoh',
      outbound: 'SENDMSG::ParseJson',
      read_only: true,
    });
  }
}

function installInbound(module) {
  if (inboundHookInstalled) return;
  const address = findMsgNoticeNtoh(module);
  if (!address) {
    send({event: 'missing_export', module: module.name, function: 'MSGNOTICE::ntoh'});
    return;
  }
  inboundHookInstalled = true;
  send({
    event: 'hooked',
    module: module.name,
    function: 'MSGNOTICE::ntoh',
    address: address.toString(),
    module_info: moduleFor(address),
    structure_size: STRUCT_SIZE,
    read_only: true,
  });
  Interceptor.attach(address, {
    onEnter() {
      this.msgnotice = this.context.ecx;
      this.callerAddress = this.returnAddress;
    },
    onLeave() {
      try {
        const record = readInbound(this.msgnotice, this.callerAddress);
        if (record) send(record);
      } catch (error) {
        send({
          event: 'diagnostic',
          at: new Date().toISOString(),
          source: 'eIMCommon.dll!MSGNOTICE::ntoh:leave',
          error: String(error),
          this_pointer: pointerValue(this.msgnotice),
        });
      }
    },
  });
  publishReady();
}

function installOutbound(module) {
  if (outboundHookInstalled) return;
  const address = findSendMsgParseJson(module);
  if (!address) {
    send({event: 'missing_export', module: module.name, function: 'SENDMSG::ParseJson'});
    return;
  }
  outboundHookInstalled = true;
  send({
    event: 'hooked',
    module: module.name,
    function: 'SENDMSG::ParseJson',
    address: address.toString(),
    module_info: moduleFor(address),
    structure_size: SENDMSG_STRUCT_SIZE,
    read_only: true,
  });
  Interceptor.attach(address, {
    onEnter() {
      this.sendmsg = this.context.ecx;
      this.callerAddress = this.returnAddress;
      this.suppressed = suppressOutboundObservation;
    },
    onLeave() {
      if (this.suppressed) return;
      try {
        const record = readOutbound(this.sendmsg, this.callerAddress);
        if (record) send(record);
      } catch (error) {
        send({
          event: 'diagnostic',
          at: new Date().toISOString(),
          source: 'eIMCommon.dll!SENDMSG::ParseJson:leave',
          error: String(error),
          this_pointer: pointerValue(this.sendmsg),
        });
      }
    },
  });
  publishReady();
}

function install(module) {
  if (!module || module.name.toLowerCase() !== 'eimcommon.dll') return;
  installInbound(module);
  installOutbound(module);
}

try {
  Process.attachModuleObserver({onAdded(module) { install(module); }});
} catch (error) {
  send({event: 'diagnostic', source: 'module_observer', error: String(error)});
}

installExistingModules();
if (!inboundHookInstalled || !outboundHookInstalled) {
  send({
    event: 'waiting_for_module',
    module: 'eIMCommon.dll',
    inbound_ready: inboundHookInstalled,
    outbound_ready: outboundHookInstalled,
  });
}

rpc.exports = {stop() { return 'ok'; }};
