'use strict';

const STRUCT_SIZE = 0x758;
const BODY_OFFSET = 0x4f;
const BODY_CAPACITY = 0x708;
const MAX_SEEN = 10000;

const seen = new Set();
const seenOrder = [];

function findExport(module, name) {
  if (typeof module.findExportByName === 'function') {
    const address = module.findExportByName(name);
    if (address) return address;
  }
  try { return module.getExportByName(name); } catch (_) { return null; }
}

function readBytes(address, size) {
  return new Uint8Array(address.readByteArray(size));
}

function hex(bytes) {
  let value = '';
  for (const byte of bytes) value += byte.toString(16).padStart(2, '0');
  return value;
}

function trimNul(bytes) {
  let end = bytes.length;
  while (end > 0 && bytes[end - 1] === 0) end -= 1;
  return bytes.slice(0, end);
}

function decodeUtf8(bytes) {
  const buffer = Memory.alloc(bytes.length + 1);
  buffer.writeByteArray(bytes);
  buffer.add(bytes.length).writeU8(0);
  try { return buffer.readUtf8String(bytes.length); } catch (_) { return ''; }
}

function fixedText(address, size) {
  const bytes = trimNul(readBytes(address, size));
  const text = decodeUtf8(bytes);
  return text || `hex:${hex(bytes)}`;
}

function remember(messageId, sessionType, senderId, receiverId, bodyHex) {
  const key = messageId !== '0'
    ? `id:${messageId}`
    : `fallback:${sessionType}:${senderId}:${receiverId}:${bodyHex}`;
  if (seen.has(key)) return false;
  seen.add(key);
  seenOrder.push(key);
  if (seenOrder.length > MAX_SEEN) seen.delete(seenOrder.shift());
  return true;
}

function readRecord(pointer, returnAddress) {
  const snapshot = pointer.readByteArray(STRUCT_SIZE);
  const sessionType = pointer.add(0x2e).readU8();
  const senderId = pointer.add(0x00).readU32();
  const receiverId = pointer.add(0x04).readU32();
  const messageId = pointer.add(0x26).readU64().toString();
  const messageType = pointer.add(0x33).readU8();
  const declaredLength = pointer.add(0x45).readU16();
  const bodyLength = Math.min(declaredLength, BODY_CAPACITY);
  const rawBody = readBytes(pointer.add(BODY_OFFSET), bodyLength);
  const textBody = rawBody.length >= 10 && rawBody.slice(0, 10).every((value) => value === 0)
    ? rawBody.slice(10)
    : rawBody;
  const body = trimNul(textBody);
  const bodyHex = hex(body);
  if (!remember(messageId, sessionType, senderId, receiverId, bodyHex)) return null;
  return {
    payload: {
      event: 'mobile_sync_sample',
      captured_at: new Date().toISOString(),
      source: 'eIMCommon.dll!MSGNOTICE::ntoh:leave',
      raw_session_type: sessionType,
      sender_id: String(senderId),
      receiver_id: String(receiverId),
      sender_role_type: pointer.add(0x08).readU8(),
      sender_role_id: String(pointer.add(0x09).readU32()),
      receiver_role_type: pointer.add(0x0d).readU8(),
      receiver_role_id: String(pointer.add(0x0e).readU32()),
      raw_session_id: fixedText(pointer.add(0x12), 20),
      message_id: messageId,
      message_type: messageType,
      message_length: declaredLength,
      message_length_within_bounds: declaredLength <= BODY_CAPACITY,
      send_time: pointer.add(0x47).readU32(),
      body_text: decodeUtf8(body),
      body_hex: bodyHex,
      body_header_hex: hex(rawBody.slice(0, Math.min(rawBody.length, 32))),
      return_address: returnAddress.toString(),
      structure_size: STRUCT_SIZE,
    },
    snapshot,
  };
}

const common = Process.getModuleByName('eIMCommon.dll');
const ntoh = findExport(common, '?ntoh@MSGNOTICE@@QAEXXZ');
if (!ntoh) throw new Error('eIMCommon.dll 缺少 MSGNOTICE::ntoh');

Interceptor.attach(ntoh, {
  onEnter() {
    this.msgnotice = this.context.ecx;
    this.caller = this.returnAddress;
  },
  onLeave() {
    try {
      if (!this.msgnotice || this.msgnotice.isNull()) return;
      const record = readRecord(this.msgnotice, this.caller);
      if (record) send(record.payload, record.snapshot);
    } catch (error) {
      send({
        event: 'mobile_sync_diagnostic',
        captured_at: new Date().toISOString(),
        error: String(error),
      });
    }
  },
});

send({
  event: 'mobile_sync_ready',
  architecture: Process.arch,
  pointer_size: Process.pointerSize,
  hook: 'eIMCommon.dll!MSGNOTICE::ntoh',
  structure_size: STRUCT_SIZE,
  read_only: true,
});
