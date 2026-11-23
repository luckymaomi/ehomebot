'use strict';

// Aggressive but read-only image-send observer.
// Never mutates arguments, memory, return values, or control flow.
// Gracefully skips missing modules so the same script can load into eIM.exe
// and CefViewWing.exe.

const PROBE = 'capture_image_send';
const SENDMSG_SIZE = 0x810;
const BODY_OFFSET = 0x3e;
const BODY_CAPACITY = 0x708;
const BODY_LENGTH_OFFSET = 0x3c;
const SESSION_TYPE_OFFSET = 0x2a;
const MESSAGE_TYPE_OFFSET = 0x2b;
const MESSAGE_ID_OFFSET = 0x22;
const SENDER_ID_OFFSET = 0x00;
const RECEIVER_ID_OFFSET = 0x0a;
const SESSION_ID_OFFSET = 0x0e;
const SEND_TIME_OFFSET = 0x36;
const ATTACHMENT_HEADER_BYTES = 346;
const FILE_NAME_OFFSET = 4;
const FILE_TOKEN_OFFSET = 305;
const FILE_TOKEN_BYTES = 28;
const IMAGE_META_SNAPSHOT = 512;
const MAX_QBA = 1024 * 1024;
const MEDIA_EXT = /\.(png|jpe?g|gif|bmp|webp|mp4|mov|avi|mkv|pdf|docx?|xlsx?|pptx?|zip|rar|7z)$/i;
const processName = Process.enumerateModules()[0] ? Process.enumerateModules()[0].name : 'unknown';

function findExport(module, name) {
  if (!module) return null;
  if (typeof module.findExportByName === 'function') return module.findExportByName(name);
  if (typeof module.getExportByName === 'function') {
    try { return module.getExportByName(name); } catch (_) { return null; }
  }
  return null;
}

function moduleByName(name) {
  try { return Process.getModuleByName(name); } catch (_) {
    try { return Process.findModuleByName(name); } catch (__) { return null; }
  }
}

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
  try {
    return Thread.backtrace(context, Backtracer.ACCURATE)
      .slice(0, 10)
      .map((address) => ({address: address.toString(), module: moduleFor(address)}));
  } catch (_) {
    return [];
  }
}

function readBytes(pointer, size) {
  if (!pointer || pointer.isNull() || size <= 0) return null;
  try { return pointer.readByteArray(size); } catch (_) { return null; }
}

function toBytes(arrayBuffer) {
  return arrayBuffer ? Array.from(new Uint8Array(arrayBuffer)) : null;
}

function hex(bytes) {
  if (!bytes) return null;
  return bytes.map((value) => ('0' + (value & 0xff).toString(16)).slice(-2)).join('');
}

function decodeUtf8(bytes) {
  if (!bytes || !bytes.length) return '';
  let text = '';
  for (let index = 0; index < bytes.length; ) {
    const first = bytes[index++];
    if (first < 0x80) {
      text += String.fromCharCode(first);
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
      text += '\ufffd';
      continue;
    }
    if (index + needed > bytes.length) {
      text += '\ufffd';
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
      text += '\ufffd';
      continue;
    }
    index += needed;
    text += String.fromCodePoint(codePoint);
  }
  return text;
}

function trimNul(bytes) {
  let end = bytes.length;
  while (end > 0 && bytes[end - 1] === 0) end -= 1;
  return bytes.slice(0, end);
}

function readU8(pointer, offset) { return pointer.add(offset).readU8(); }
function readU16(pointer, offset) { return pointer.add(offset).readU16(); }
function readU32(pointer, offset) { return pointer.add(offset).readU32(); }

function readU64String(pointer, offset) {
  const low = pointer.add(offset).readU32();
  const high = pointer.add(offset + 4).readU32();
  if (high === 0) return String(low >>> 0);
  return (BigInt(high >>> 0) * 0x100000000n + BigInt(low >>> 0)).toString();
}

function stackArgument(context, index) {
  try { return context.esp.add(4 + index * Process.pointerSize).readPointer(); } catch (_) { return null; }
}

function stackU32(context, index) {
  try { return context.esp.add(4 + index * Process.pointerSize).readU32(); } catch (_) { return null; }
}

function readWide(pointer, maxChars) {
  if (!pointer || pointer.isNull()) return null;
  const chars = [];
  for (let index = 0; index < maxChars; index++) {
    const value = pointer.add(index * 2).readU16();
    if (value === 0) break;
    chars.push(value);
  }
  return String.fromCharCode.apply(null, chars);
}

function qByteArrayBytes(object) {
  if (!object || object.isNull()) return {error: 'null_object', bytes: null, size: null};
  try {
    const dataObject = object.readPointer();
    const size = dataObject.add(4).readS32();
    const offset = dataObject.add(12).readS32();
    if (size < 0 || size > MAX_QBA || offset < 0 || offset > MAX_QBA) {
      return {error: 'invalid_layout', bytes: null, size, offset};
    }
    const data = size > 0 ? dataObject.add(offset).readByteArray(size) : null;
    return {error: null, bytes: toBytes(data), size, offset, data_object: dataObject.toString()};
  } catch (error) {
    return {error: String(error), bytes: null, size: null};
  }
}

function sessionTypeName(value) {
  if (value === 0) return 'personal';
  if (value === 1) return 'group';
  if (value === 3) return 'mobile_personal_sync';
  if (value === 4) return 'mobile_group_sync';
  return 'unknown';
}

function messageTypeHint(value) {
  if (value === 0) return 'text';
  if (value === 1) return 'image';
  if (value === 2) return 'voice';
  if (value === 3) return 'file_or_local_video_candidate';
  if (value === 4) return 'video';
  if (value === 7) return 'long_text';
  return 'unknown';
}

function parseAttachment(bodyBytes) {
  if (!bodyBytes || bodyBytes.length < ATTACHMENT_HEADER_BYTES) {
    return {ok: false, reason: 'body_too_short', body_length: bodyBytes ? bodyBytes.length : 0};
  }
  const marker = bodyBytes.slice(333, 346);
  if (!marker.every((value) => value === 0)) {
    return {ok: false, reason: 'attachment_marker_mismatch', marker_hex: hex(marker)};
  }
  const fileName = decodeUtf8(trimNul(bodyBytes.slice(FILE_NAME_OFFSET, FILE_TOKEN_OFFSET)));
  const fileToken = decodeUtf8(bodyBytes.slice(FILE_TOKEN_OFFSET, FILE_TOKEN_OFFSET + FILE_TOKEN_BYTES));
  if (!fileName || !fileToken || fileToken.indexOf('\0') >= 0) {
    return {ok: false, reason: 'name_or_token_invalid', file_name: fileName || null};
  }
  const headerValue =
    ((bodyBytes[0] & 0xff) << 24) |
    ((bodyBytes[1] & 0xff) << 16) |
    ((bodyBytes[2] & 0xff) << 8) |
    (bodyBytes[3] & 0xff);
  return {
    ok: true,
    file_name: fileName,
    file_token: fileToken,
    header_value: headerValue >>> 0,
    header_bytes: ATTACHMENT_HEADER_BYTES,
    tail_length: Math.max(0, bodyBytes.length - ATTACHMENT_HEADER_BYTES),
    tail_hex_prefix: hex(bodyBytes.slice(ATTACHMENT_HEADER_BYTES, ATTACHMENT_HEADER_BYTES + 32)),
  };
}

function decodeSendmsg(pointer) {
  if (!pointer || pointer.isNull()) return {decode_error: 'null_pointer'};
  try {
    const sessionType = readU8(pointer, SESSION_TYPE_OFFSET);
    const messageType = readU8(pointer, MESSAGE_TYPE_OFFSET);
    const messageLength = readU16(pointer, BODY_LENGTH_OFFSET);
    const cappedLength = Math.min(messageLength, BODY_CAPACITY);
    const bodyBytes = toBytes(readBytes(pointer.add(BODY_OFFSET), cappedLength));
    const sessionIdBytes = toBytes(readBytes(pointer.add(SESSION_ID_OFFSET), 20));
    return {
      sender_id: readU32(pointer, SENDER_ID_OFFSET),
      receiver_id: readU32(pointer, RECEIVER_ID_OFFSET),
      session_id: sessionIdBytes ? decodeUtf8(trimNul(sessionIdBytes)) || null : null,
      message_id: readU64String(pointer, MESSAGE_ID_OFFSET),
      session_type: sessionType,
      session_type_name: sessionTypeName(sessionType),
      message_type: messageType,
      message_type_hint: messageTypeHint(messageType),
      send_time: readU32(pointer, SEND_TIME_OFFSET),
      msg_len: messageLength,
      body_hex_prefix: hex(bodyBytes ? bodyBytes.slice(0, 64) : null),
      body_length: bodyBytes ? bodyBytes.length : 0,
      looks_like_text_subheader: Boolean(
        bodyBytes && bodyBytes.length >= 10 && bodyBytes.slice(0, 10).every((value) => value === 0)
      ),
      attachment: parseAttachment(bodyBytes),
    };
  } catch (error) {
    return {decode_error: String(error)};
  }
}

function emit(payload, data) {
  send({...payload, probe: PROBE, process_name: processName, pid: Process.id, read_only: true}, data || null);
}

const hooked = [];
function hook(name, address, callbacks) {
  if (!address) {
    emit({event: 'missing_hook', function: name});
    return false;
  }
  Interceptor.attach(address, callbacks);
  hooked.push({function: name, address: address.toString(), module: moduleFor(address)});
  emit({event: 'hooked', function: name, address: address.toString(), module: moduleFor(address)});
  return true;
}

// ---- Qt helpers (optional, call-only; never replace) ----
const qt = moduleByName('Qt5Core.dll');
const qtNet = moduleByName('Qt5Network.dll');
let qJsonDocumentFromObject = null;
let qJsonDocumentToJson = null;
let qJsonDocumentDtor = null;
let qNetworkRequestUrl = null;
let qNetworkReplyUrl = null;
let qIODeviceReadAll = null;
let qUrlToEncoded = null;
let qStringToUtf8 = null;

function qbaText(object) {
  const snapshot = qByteArrayBytes(object);
  if (snapshot.error || !snapshot.bytes) return {error: snapshot.error || 'empty', text: null, size: snapshot.size};
  return {error: null, text: decodeUtf8(snapshot.bytes), size: snapshot.size, hex_prefix: hex(snapshot.bytes.slice(0, 96))};
}

if (qt) {
  try {
    qJsonDocumentFromObject = new NativeFunction(
      findExport(qt, '??0QJsonDocument@@QAE@ABVQJsonObject@@@Z'),
      'pointer',
      ['pointer', 'pointer'],
      'thiscall'
    );
    qJsonDocumentToJson = new NativeFunction(
      findExport(qt, '?toJson@QJsonDocument@@QBE?AVQByteArray@@W4JsonFormat@1@@Z'),
      'pointer',
      ['pointer', 'pointer', 'int'],
      'thiscall'
    );
    qJsonDocumentDtor = new NativeFunction(
      findExport(qt, '??1QJsonDocument@@QAE@XZ'),
      'void',
      ['pointer'],
      'thiscall'
    );
    qStringToUtf8 = new NativeFunction(
      findExport(qt, '?toUtf8@QString@@QBE?AVQByteArray@@XZ'),
      'pointer',
      ['pointer', 'pointer'],
      'thiscall'
    );
    qUrlToEncoded = new NativeFunction(
      findExport(qt, '?toEncoded@QUrl@@QBE?AVQByteArray@@V?$QUrlTwoFlags@W4UrlFormattingOption@QUrl@@W4ComponentFormattingOption@2@@@@Z'),
      'pointer',
      ['pointer', 'pointer', 'uint'],
      'thiscall'
    );
    // Prefer peek: readAll would consume the reply and can break the client parser.
    qIODeviceReadAll = new NativeFunction(
      findExport(qt, '?peek@QIODevice@@QAE?AVQByteArray@@_J@Z'),
      'pointer',
      ['pointer', 'pointer', 'int64'],
      'thiscall'
    );
  } catch (error) {
    emit({event: 'qt_helper_error', detail: String(error)});
  }
}

if (qtNet) {
  try {
    qNetworkRequestUrl = new NativeFunction(
      findExport(qtNet, '?url@QNetworkRequest@@QBE?AVQUrl@@XZ'),
      'pointer',
      ['pointer', 'pointer'],
      'thiscall'
    );
    qNetworkReplyUrl = new NativeFunction(
      findExport(qtNet, '?url@QNetworkReply@@QBE?AVQUrl@@XZ'),
      'pointer',
      ['pointer', 'pointer'],
      'thiscall'
    );
  } catch (error) {
    emit({event: 'qt_network_helper_error', detail: String(error)});
  }
}

function serializeJsonObject(jsonObject) {
  if (!qJsonDocumentFromObject || !qJsonDocumentToJson || !qJsonDocumentDtor) {
    return {error: 'qt_json_helpers_unavailable'};
  }
  if (!jsonObject || jsonObject.isNull()) return {error: 'null_json_object'};
  const document = Memory.alloc(8);
  const byteArray = Memory.alloc(8);
  try {
    document.writeByteArray([0, 0, 0, 0, 0, 0, 0, 0]);
    byteArray.writeByteArray([0, 0, 0, 0, 0, 0, 0, 0]);
    qJsonDocumentFromObject(document, jsonObject);
    // JsonFormat Compact = 0
    qJsonDocumentToJson(document, byteArray, 0);
    const text = qbaText(byteArray);
    qJsonDocumentDtor(document);
    return text;
  } catch (error) {
    try { qJsonDocumentDtor(document); } catch (_) {}
    return {error: String(error)};
  }
}

function encodeUrlObject(urlPointer) {
  if (!qUrlToEncoded || !urlPointer || urlPointer.isNull()) return {error: 'url_helpers_unavailable'};
  const encoded = Memory.alloc(8);
  try {
    encoded.writeByteArray([0, 0, 0, 0, 0, 0, 0, 0]);
    qUrlToEncoded(urlPointer, encoded, 0);
    return qbaText(encoded);
  } catch (error) {
    return {error: String(error)};
  }
}

function requestUrlText(requestPointer) {
  if (!qNetworkRequestUrl) return {error: 'qt_url_helpers_unavailable'};
  if (!requestPointer || requestPointer.isNull()) return {error: 'null_request'};
  const url = Memory.alloc(8);
  try {
    url.writeByteArray([0, 0, 0, 0, 0, 0, 0, 0]);
    qNetworkRequestUrl(requestPointer, url);
    return encodeUrlObject(url);
  } catch (error) {
    return {error: String(error)};
  }
}

function replyUrlText(replyPointer) {
  if (!qNetworkReplyUrl) return {error: 'qt_reply_url_unavailable'};
  if (!replyPointer || replyPointer.isNull()) return {error: 'null_reply'};
  const url = Memory.alloc(8);
  try {
    url.writeByteArray([0, 0, 0, 0, 0, 0, 0, 0]);
    qNetworkReplyUrl(replyPointer, url);
    return encodeUrlObject(url);
  } catch (error) {
    return {error: String(error)};
  }
}

function readAllText(devicePointer) {
  if (!qIODeviceReadAll || !devicePointer || devicePointer.isNull()) {
    return {error: 'peek_unavailable'};
  }
  const byteArray = Memory.alloc(8);
  try {
    byteArray.writeByteArray([0, 0, 0, 0, 0, 0, 0, 0]);
    // Peek up to 64 KiB without consuming the QIODevice buffer.
    qIODeviceReadAll(devicePointer, byteArray, int64(64 * 1024));
    const text = qbaText(byteArray);
    if (text.text && text.text.length > 8192) {
      return {
        error: null,
        text: text.text.slice(0, 8192),
        truncated: true,
        size: text.size,
        hex_prefix: text.hex_prefix,
        method: 'peek',
      };
    }
    return {...text, truncated: false, method: 'peek'};
  } catch (error) {
    return {error: String(error), method: 'peek'};
  }
}

function looksLikeUploadUrl(urlText) {
  if (!urlText) return false;
  return /file-upload-server|chunk\/(token|upload|mergeFiles)|requestToken|downloadV2/i.test(urlText);
}

function qstringText(qstringPointer) {
  if (!qStringToUtf8 || !qstringPointer || qstringPointer.isNull()) return null;
  const byteArray = Memory.alloc(8);
  try {
    byteArray.writeByteArray([0, 0, 0, 0, 0, 0, 0, 0]);
    qStringToUtf8(qstringPointer, byteArray);
    return qbaText(byteArray).text;
  } catch (_) {
    return null;
  }
}

// ---- SENDMSG + image meta (eIMCommon) ----
const common = moduleByName('eIMCommon.dll');
if (common) {
  const sendmsgTargets = [
    {name: 'SENDMSG::ParseJson', symbol: '?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z'},
    {name: 'SENDMSG::hton', symbol: '?hton@SENDMSG@@QAEXXZ'},
    {name: 'SENDMSG::len', symbol: '?len@SENDMSG@@QAEHXZ'},
  ];
  for (const target of sendmsgTargets) {
    const address = findExport(common, target.symbol);
    hook(target.name, address, {
      onEnter(args) {
        this.pointer = this.context.ecx;
        this.retAddr = this.returnAddress;
        this.jsonObject = target.name.indexOf('ParseJson') >= 0 ? stackArgument(this.context, 0) : null;
        const payload = {
          event: 'sendmsg_call',
          function: target.name,
          phase: 'enter',
          at: new Date().toISOString(),
          this_pointer: ptrValue(this.pointer),
          json_object: ptrValue(this.jsonObject),
          return_address: ptrValue(this.retAddr),
          caller: moduleFor(this.retAddr),
          backtrace: backtrace(this.context),
          decoded: null,
        };
        if (this.jsonObject) {
          payload.json = serializeJsonObject(this.jsonObject);
        }
        emit(payload, readBytes(this.pointer, SENDMSG_SIZE));
      },
      onLeave(retval) {
        const payload = {
          event: 'sendmsg_call',
          function: target.name,
          phase: 'leave',
          at: new Date().toISOString(),
          this_pointer: ptrValue(this.pointer),
          return_address: ptrValue(this.retAddr),
          caller: moduleFor(this.retAddr),
          backtrace: backtrace(this.context),
          decoded: decodeSendmsg(this.pointer),
        };
        if (target.name.indexOf('len') >= 0) payload.len_return = retval.toInt32();
        emit(payload, readBytes(this.pointer, SENDMSG_SIZE));
      },
    });
  }

  const imageMetaTargets = [
    {name: '_FILE_IMAGE_META::Assignment', symbol: '?Assignment@_FILE_IMAGE_META@@QAEXABVQByteArray@@@Z', hasQba: true},
    {name: '_FILE_IMAGE_META::hton', symbol: '?hton@_FILE_IMAGE_META@@QAEXXZ', hasQba: false},
    {name: '_FILE_IMAGE_META::len', symbol: '?len@_FILE_IMAGE_META@@QAEHXZ', hasQba: false},
    {name: '_FILE_META::Assignment', symbol: '?Assignment@_FILE_META@@QAEXABVQByteArray@@@Z', hasQba: true},
  ];
  for (const target of imageMetaTargets) {
    const address = findExport(common, target.symbol);
    hook(target.name, address, {
      onEnter(args) {
        this.pointer = this.context.ecx;
        const qba = target.hasQba ? stackArgument(this.context, 0) : null;
        const qbaSnap = qba ? qByteArrayBytes(qba) : null;
        const head = readBytes(this.pointer, IMAGE_META_SNAPSHOT);
        const headBytes = toBytes(head);
        emit({
          event: 'file_meta_call',
          function: target.name,
          phase: 'enter',
          at: new Date().toISOString(),
          this_pointer: ptrValue(this.pointer),
          caller: moduleFor(this.returnAddress),
          backtrace: backtrace(this.context),
          qba_size: qbaSnap ? qbaSnap.size : null,
          qba_error: qbaSnap ? qbaSnap.error : null,
          qba_hex_prefix: qbaSnap && qbaSnap.bytes ? hex(qbaSnap.bytes.slice(0, 96)) : null,
          attachment: parseAttachment(qbaSnap && qbaSnap.bytes ? qbaSnap.bytes : headBytes),
          head_hex_prefix: hex(headBytes ? headBytes.slice(0, 64) : null),
        }, head);
      },
      onLeave(retval) {
        const head = readBytes(this.pointer, IMAGE_META_SNAPSHOT);
        const headBytes = toBytes(head);
        emit({
          event: 'file_meta_call',
          function: target.name,
          phase: 'leave',
          at: new Date().toISOString(),
          this_pointer: ptrValue(this.pointer),
          len_return: target.name.indexOf('len') >= 0 ? retval.toInt32() : null,
          attachment: parseAttachment(headBytes),
          head_hex_prefix: hex(headBytes ? headBytes.slice(0, 64) : null),
        }, head);
      },
    });
  }
}

// ---- WinHTTP ----
const winhttp = moduleByName('winhttp.dll');
if (winhttp) {
  hook('WinHttpConnect', findExport(winhttp, 'WinHttpConnect'), {
    onEnter(args) {
      emit({
        event: 'winhttp',
        function: 'WinHttpConnect',
        at: new Date().toISOString(),
        server: readWide(args[1], 512),
        port: args[2].toInt32(),
        caller: moduleFor(this.returnAddress),
        backtrace: backtrace(this.context),
      });
    },
  });
  hook('WinHttpOpenRequest', findExport(winhttp, 'WinHttpOpenRequest'), {
    onEnter(args) {
      emit({
        event: 'winhttp',
        function: 'WinHttpOpenRequest',
        at: new Date().toISOString(),
        verb: readWide(args[1], 32),
        object_name: readWide(args[2], 2048),
        version: readWide(args[3], 64),
        referrer: readWide(args[4], 1024),
        caller: moduleFor(this.returnAddress),
        backtrace: backtrace(this.context),
      });
    },
  });
  hook('WinHttpSendRequest', findExport(winhttp, 'WinHttpSendRequest'), {
    onEnter(args) {
      const headers = readWide(args[1], 4096);
      const optionalLength = args[4].toInt32();
      const totalLength = args[5].toInt32();
      let optionalHex = null;
      try {
        if (!args[3].isNull() && optionalLength > 0) {
          optionalHex = hex(toBytes(args[3].readByteArray(Math.min(optionalLength, 256))));
        }
      } catch (_) {}
      emit({
        event: 'winhttp',
        function: 'WinHttpSendRequest',
        at: new Date().toISOString(),
        headers,
        optional_length: optionalLength,
        total_length: totalLength,
        optional_hex_prefix: optionalHex,
        caller: moduleFor(this.returnAddress),
        backtrace: backtrace(this.context),
      });
    },
  });
  hook('WinHttpWriteData', findExport(winhttp, 'WinHttpWriteData'), {
    onEnter(args) {
      emit({
        event: 'winhttp',
        function: 'WinHttpWriteData',
        at: new Date().toISOString(),
        length: args[2].toInt32(),
        caller: moduleFor(this.returnAddress),
      });
    },
  });
}

// ---- Qt Network ----
if (qtNet) {
  const opNames = {1: 'Head', 2: 'Get', 3: 'Put', 4: 'Post', 5: 'Delete', 6: 'Custom'};
  const trackedReplies = {};

  function emitQtNet(functionName, invocation, requestArgIndex, operation) {
    const request = stackArgument(invocation.context, requestArgIndex);
    emit({
      event: 'qt_network',
      function: functionName,
      at: new Date().toISOString(),
      operation,
      operation_name: operation === null || operation === undefined ? null : (opNames[operation] || String(operation)),
      request: ptrValue(request),
      url: requestUrlText(request),
      caller: moduleFor(invocation.returnAddress),
      backtrace: backtrace(invocation.context),
    });
  }

  function trackReply(replyPointer, url, source) {
    if (!replyPointer || replyPointer.isNull()) return;
    const key = replyPointer.toString();
    trackedReplies[key] = {
      url: url || null,
      source: source,
      at: new Date().toISOString(),
    };
  }

  function emitUploadResponse(replyPointer, source) {
    if (!replyPointer || replyPointer.isNull()) return;
    const key = replyPointer.toString();
    const tracked = trackedReplies[key] || null;
    const url = (tracked && tracked.url && tracked.url.text) ? tracked.url : replyUrlText(replyPointer);
    const urlText = url && url.text ? url.text : '';
    const interesting = looksLikeUploadUrl(urlText) || Boolean(tracked);
    if (!interesting) return;
    emit({
      event: 'upload_http_response',
      at: new Date().toISOString(),
      source: source,
      reply: key,
      tracked: Boolean(tracked),
      tracked_source: tracked ? tracked.source : null,
      url: url,
      body: readAllText(replyPointer),
    });
    delete trackedReplies[key];
  }

  hook('QNetworkAccessManager::createRequest', findExport(qtNet, '?createRequest@QNetworkAccessManager@@MAEPAVQNetworkReply@@W4Operation@1@ABVQNetworkRequest@@PAVQIODevice@@@Z'), {
    onEnter(args) {
      const operation = stackU32(this.context, 0);
      this.__req = stackArgument(this.context, 1);
      this.__url = requestUrlText(this.__req);
      emitQtNet('QNetworkAccessManager::createRequest', this, 1, operation);
    },
    onLeave(retval) {
      const urlText = this.__url && this.__url.text ? this.__url.text : '';
      if (looksLikeUploadUrl(urlText)) {
        trackReply(retval, this.__url, 'createRequest');
        emit({
          event: 'upload_reply_created',
          at: new Date().toISOString(),
          reply: ptrValue(retval),
          url: this.__url,
        });
      }
    },
  });
  for (const item of [
    {name: 'QNetworkAccessManager::get', symbol: '?get@QNetworkAccessManager@@QAEPAVQNetworkReply@@ABVQNetworkRequest@@@Z', op: 2, bodyIndex: null},
    {name: 'QNetworkAccessManager::post(QByteArray)', symbol: '?post@QNetworkAccessManager@@QAEPAVQNetworkReply@@ABVQNetworkRequest@@ABVQByteArray@@@Z', op: 4, bodyIndex: 1},
    {name: 'QNetworkAccessManager::post(QIODevice)', symbol: '?post@QNetworkAccessManager@@QAEPAVQNetworkReply@@ABVQNetworkRequest@@PAVQIODevice@@@Z', op: 4, bodyIndex: null},
    {name: 'QNetworkAccessManager::post(QHttpMultiPart)', symbol: '?post@QNetworkAccessManager@@QAEPAVQNetworkReply@@ABVQNetworkRequest@@PAVQHttpMultiPart@@@Z', op: 4, bodyIndex: null},
    {name: 'QNetworkAccessManager::put(QByteArray)', symbol: '?put@QNetworkAccessManager@@QAEPAVQNetworkReply@@ABVQNetworkRequest@@ABVQByteArray@@@Z', op: 3, bodyIndex: 1},
    {name: 'QNetworkAccessManager::put(QIODevice)', symbol: '?put@QNetworkAccessManager@@QAEPAVQNetworkReply@@ABVQNetworkRequest@@PAVQIODevice@@@Z', op: 3, bodyIndex: null},
  ]) {
    hook(item.name, findExport(qtNet, item.symbol), {
      onEnter(args) {
        this.__url = requestUrlText(stackArgument(this.context, 0));
        emitQtNet(item.name, this, 0, item.op);
        const urlText = this.__url && this.__url.text ? this.__url.text : '';
        if (!looksLikeUploadUrl(urlText)) return;
        let body = null;
        if (item.bodyIndex !== null) {
          body = qbaText(stackArgument(this.context, item.bodyIndex));
        }
        emit({
          event: 'upload_http_request',
          at: new Date().toISOString(),
          function: item.name,
          url: this.__url,
          body: body,
          caller: moduleFor(this.returnAddress),
          backtrace: backtrace(this.context),
        });
      },
      onLeave(retval) {
        const urlText = this.__url && this.__url.text ? this.__url.text : '';
        if (looksLikeUploadUrl(urlText)) trackReply(retval, this.__url, item.name);
      },
    });
  }

  // Prefer QNetworkReply::finished: NAM::finished is easy to miss via moc/signal paths.
  hook('QNetworkReply::finished', findExport(qtNet, '?finished@QNetworkReply@@QAEXXZ'), {
    onEnter(args) {
      emitUploadResponse(this.context.ecx, 'QNetworkReply::finished');
    },
  });
  hook('QNetworkAccessManager::finished', findExport(qtNet, '?finished@QNetworkAccessManager@@QAEXPAVQNetworkReply@@@Z'), {
    onEnter(args) {
      emitUploadResponse(stackArgument(this.context, 0), 'QNetworkAccessManager::finished');
    },
  });

  hook('QHttpPart::setBody', findExport(qtNet, '?setBody@QHttpPart@@QAEXABVQByteArray@@@Z'), {
    onEnter(args) {
      const body = qbaText(stackArgument(this.context, 0));
      const large = body && typeof body.size === 'number' && body.size > 4096;
      emit({
        event: 'http_multipart_part',
        function: 'QHttpPart::setBody',
        at: new Date().toISOString(),
        body_size: body ? body.size : null,
        body_text: large ? null : (body ? body.text : null),
        body_hex_prefix: body ? body.hex_prefix : null,
        body_omitted_large: Boolean(large),
        caller: moduleFor(this.returnAddress),
        backtrace: backtrace(this.context),
      });
    },
  });
  hook('QHttpPart::setRawHeader', findExport(qtNet, '?setRawHeader@QHttpPart@@QAEXABVQByteArray@@0@Z'), {
    onEnter(args) {
      const header = qbaText(stackArgument(this.context, 0));
      const value = qbaText(stackArgument(this.context, 1));
      emit({
        event: 'http_multipart_part',
        function: 'QHttpPart::setRawHeader',
        at: new Date().toISOString(),
        header: header ? header.text : null,
        value: value ? value.text : null,
        caller: moduleFor(this.returnAddress),
      });
    },
  });
  hook('QHttpMultiPart::append', findExport(qtNet, '?append@QHttpMultiPart@@QAEXABVQHttpPart@@@Z'), {
    onEnter(args) {
      emit({
        event: 'http_multipart_part',
        function: 'QHttpMultiPart::append',
        at: new Date().toISOString(),
        part: ptrValue(stackArgument(this.context, 0)),
        caller: moduleFor(this.returnAddress),
      });
    },
  });

  hook('QNetworkReply::uploadProgress', findExport(qtNet, '?uploadProgress@QNetworkReply@@QAEX_J0@Z'), {
    onEnter(args) {
      emit({
        event: 'qt_upload_progress',
        at: new Date().toISOString(),
        bytes_sent: args[0].toString(),
        bytes_total: args[1].toString(),
        caller: moduleFor(this.returnAddress),
      });
    },
  });
}

// ---- local media file opens ----
const kernel = moduleByName('KERNEL32.dll') || moduleByName('kernel32.dll');
if (kernel) {
  hook('CreateFileW', findExport(kernel, 'CreateFileW'), {
    onEnter(args) {
      const path = readWide(args[0], 1024);
      if (!path || !MEDIA_EXT.test(path)) return;
      // Drop UI chrome noise; keep Desktop picks and ehome Images cache copies.
      if (!/\\Desktop\\|\\Images\\|\\Temp\\|\\AppData\\Local\\Temp\\/i.test(path)) return;
      emit({
        event: 'media_open',
        function: 'CreateFileW',
        at: new Date().toISOString(),
        path,
        desired_access: args[1].toUInt32 ? args[1].toUInt32() : args[1].toInt32(),
        caller: moduleFor(this.returnAddress),
        backtrace: backtrace(this.context),
      });
    },
  });
}

// ---- command=61 dispatcher on eIM.exe when signatures match ----
const eim = moduleByName('eIM.exe');
if (eim) {
  try {
    const dispatcher = eim.base.add(0x332540);
    const bytes = toBytes(dispatcher.readByteArray(4));
    if (bytes && bytes[0] === 0x55 && bytes[1] === 0x8d && bytes[2] === 0xac && bytes[3] === 0x24) {
      hook('eIM.exe!command61_dispatcher', dispatcher, {
        onEnter(args) {
          const command = stackU32(this.context, 0);
          if (command !== 61) return;
          this.track = true;
          emit({
            event: 'command61',
            phase: 'enter',
            at: new Date().toISOString(),
            command,
            json_or_arg: ptrValue(stackArgument(this.context, 1)),
            caller: moduleFor(this.returnAddress),
            backtrace: backtrace(this.context),
          });
        },
        onLeave(retval) {
          if (!this.track) return;
          emit({event: 'command61', phase: 'leave', at: new Date().toISOString()});
        },
      });
    } else {
      emit({event: 'dispatcher_signature_mismatch', entry: dispatcher.toString(), bytes: hex(bytes)});
    }
  } catch (error) {
    emit({event: 'dispatcher_hook_error', detail: String(error)});
  }
}

emit({
  event: 'probe_ready',
  scope: 'image_send_full_readonly',
  hooked_count: hooked.length,
  hooked,
  modules: {
    eIMCommon: !!common,
    Qt5Core: !!qt,
    Qt5Network: !!qtNet,
    winhttp: !!winhttp,
    eIM: !!eim,
  },
  note: 'manual UI image send only; no auto send; hooks are read-only',
});
