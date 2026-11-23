'use strict';

// Read-only locator for high-level image upload entry candidates.
// Mode is injected by the Python wrapper:
//   locate       -> string xrefs + nearest function prologues
//   watch_callers -> attach to candidate entries and emit backtraces only
const MODE = __MODE__;
const WATCH_OFFSETS = __WATCH_OFFSETS__;
const PROBE = 'locate_upload_entry';

function emit(payload) {
  send({...payload, probe: PROBE, read_only: true, mode: MODE, pid: Process.id});
}

function moduleByName(name) {
  try { return Process.getModuleByName(name); } catch (_) {
    try { return Process.findModuleByName(name); } catch (__) { return null; }
  }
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
      .slice(0, 16)
      .map((address) => ({address: address.toString(), module: moduleFor(address)}));
  } catch (_) {
    return [];
  }
}

function utf8Pattern(text) {
  return text.split('').map((ch) => ('0' + ch.charCodeAt(0).toString(16)).slice(-2)).join(' ');
}

function nearestFunction(address) {
  for (let delta = 0; delta < 0x1000; delta++) {
    const pointer = address.sub(delta);
    try {
      const b0 = pointer.readU8();
      const b1 = pointer.add(1).readU8();
      const b2 = pointer.add(2).readU8();
      const b3 = pointer.add(3).readU8();
      if (b0 === 0x55 && b1 === 0x8b && b2 === 0xec) {
        return {entry: pointer, prologue: '55 8B EC', delta};
      }
      if (b0 === 0x55 && b1 === 0x8d && b2 === 0xac && b3 === 0x24) {
        return {entry: pointer, prologue: '55 8D AC 24', delta};
      }
    } catch (_) {
      return null;
    }
  }
  return null;
}

function absoluteLePattern(address) {
  const value = address.toUInt32();
  return [0, 8, 16, 24].map((shift) => ('0' + ((value >>> shift) & 0xff).toString(16)).slice(-2)).join(' ');
}

function readBytesHex(address, size) {
  try {
    const bytes = Array.from(new Uint8Array(address.readByteArray(size)));
    return bytes.map((value) => ('0' + value.toString(16)).slice(-2)).join(' ');
  } catch (_) {
    return null;
  }
}

const eim = moduleByName('eIM.exe');
if (!eim) {
  emit({event: 'error', detail: 'eIM.exe module missing'});
} else if (MODE === 'locate') {
  const targets = [
    {name: 'begin_upload', string: 'begin upload..name'},
    {name: 'token_ok', string: 'The file token is successfully obtained'},
    {name: 'merge_begin', string: 'begin send merge req'},
    {name: 'upload_finished', string: 'upload finished..file'},
    {name: 'skip_upload', string: 'not need to upload'},
    {name: 'task_class', string: 'eIMFragmentUploadFileAndImageTask'},
    {name: 'request_token_sym', string: 'requestToken'},
    {name: 'parse_token_sym', string: 'parseTokenReq'},
    {name: 'send_merge_sym', string: 'sendMergeReq'},
  ];
  const results = [];
  for (const target of targets) {
    const hits = Memory.scanSync(eim.base, eim.size, utf8Pattern(target.string));
    const item = {name: target.name, string: target.string, count: hits.length, hits: []};
    for (const hit of hits.slice(0, 4)) {
      const stringOffset = hit.address.sub(eim.base).toString();
      let codeHits = [];
      try {
        codeHits = Memory.scanSync(eim.base, eim.size, absoluteLePattern(hit.address)).slice(0, 12);
      } catch (_) {}
      const refs = [];
      for (const codeHit of codeHits) {
        const nearest = nearestFunction(codeHit.address);
        refs.push({
          code_offset: codeHit.address.sub(eim.base).toString(),
          function_entry: nearest ? nearest.entry.sub(eim.base).toString() : null,
          prologue: nearest ? nearest.prologue : null,
          delta_to_entry: nearest ? nearest.delta : null,
          entry_bytes: nearest ? readBytesHex(nearest.entry, 16) : null,
        });
      }
      item.hits.push({string_offset: stringOffset, code_refs: refs});
    }
    results.push(item);
  }

  // Deduplicate candidate function entries for watch mode.
  const entries = {};
  for (const item of results) {
    for (const hit of item.hits) {
      for (const ref of hit.code_refs) {
        if (!ref.function_entry) continue;
        if (!entries[ref.function_entry]) {
          entries[ref.function_entry] = {
            offset: ref.function_entry,
            prologue: ref.prologue,
            entry_bytes: ref.entry_bytes,
            evidence: [],
          };
        }
        entries[ref.function_entry].evidence.push({
          string_name: item.name,
          string: item.string,
          code_offset: ref.code_offset,
          delta_to_entry: ref.delta_to_entry,
        });
      }
    }
  }

  emit({
    event: 'locate_result',
    eim_base: eim.base.toString(),
    eim_size: eim.size,
    results,
    candidate_entries: Object.keys(entries).sort().map((key) => entries[key]),
  });
} else if (MODE === 'watch_callers') {
  const qt = moduleByName('Qt5Core.dll');
  let qStringToUtf8 = null;
  function qbaText(object) {
    if (!object || object.isNull()) return null;
    try {
      const dataObject = object.readPointer();
      const size = dataObject.add(4).readS32();
      const offset = dataObject.add(12).readS32();
      if (size < 0 || size > 4096 || offset < 0 || offset > 4096) return null;
      const bytes = size > 0 ? Array.from(new Uint8Array(dataObject.add(offset).readByteArray(size))) : [];
      return bytes.map((value) => String.fromCharCode(value)).join('');
    } catch (_) {
      return null;
    }
  }
  function tryQString(pointer) {
    if (!qStringToUtf8 || !pointer || pointer.isNull()) return null;
    // Reject obviously non-heap values.
    const value = pointer.toUInt32 ? pointer.toUInt32() : 0;
    if (value < 0x10000) return null;
    const byteArray = Memory.alloc(8);
    try {
      byteArray.writeByteArray([0, 0, 0, 0, 0, 0, 0, 0]);
      qStringToUtf8(pointer, byteArray);
      const text = qbaText(byteArray);
      if (!text || text.length === 0 || text.length > 1024) return null;
      return text;
    } catch (_) {
      return null;
    }
  }

  function looksLikePath(text) {
    if (!text) return false;
    return /[\\\/].+\.(png|jpe?g|gif|bmp|webp|mp4|pdf)$/i.test(text) ||
      /Images\\|Desktop\\|ehome\\data\\/i.test(text);
  }

  function scanObjectPaths(objectPointer, label) {
    if (!objectPointer || objectPointer.isNull()) return [];
    const found = [];
    // Qt objects often keep QString members inline in the first few hundred bytes.
    for (let offset = 0; offset <= 0x280; offset += 4) {
      try {
        const slot = objectPointer.add(offset);
        // Treat slot both as inline QString and as QString*.
        const inlineText = tryQString(slot);
        if (looksLikePath(inlineText)) {
          found.push({label, kind: 'inline_qstring', offset, text: inlineText});
        }
        const pointed = slot.readPointer();
        const pointedText = tryQString(pointed);
        if (looksLikePath(pointedText)) {
          found.push({label, kind: 'qstring_pointer', offset, text: pointedText});
        }
      } catch (_) {}
      if (found.length >= 8) break;
    }
    return found;
  }
  if (qt) {
    try {
      const exportAddress = qt.findExportByName
        ? qt.findExportByName('?toUtf8@QString@@QBE?AVQByteArray@@XZ')
        : null;
      if (exportAddress) {
        qStringToUtf8 = new NativeFunction(exportAddress, 'pointer', ['pointer', 'pointer'], 'thiscall');
      }
    } catch (error) {
      emit({event: 'qt_helper_error', detail: String(error)});
    }
  }

  const hooked = [];
  for (const offsetText of WATCH_OFFSETS) {
    const offset = ptr(offsetText);
    const entry = eim.base.add(offset);
    try {
      const bytes = readBytesHex(entry, 4);
      Interceptor.attach(entry, {
        onEnter(args) {
          const arg0 = (() => { try { return this.context.esp.add(4).readPointer(); } catch (_) { return null; } })();
          const arg1 = (() => { try { return this.context.esp.add(8).readPointer(); } catch (_) { return null; } })();
          const arg2 = (() => { try { return this.context.esp.add(12).readPointer(); } catch (_) { return null; } })();
          const thisPointer = this.context.ecx;
          const pathHits = []
            .concat(scanObjectPaths(thisPointer, 'this'))
            .concat(scanObjectPaths(arg0, 'arg0'))
            .concat(scanObjectPaths(arg1, 'arg1'));
          emit({
            event: 'upload_candidate_call',
            at: new Date().toISOString(),
            entry_offset: offsetText,
            this_pointer: thisPointer ? thisPointer.toString() : null,
            arg0: arg0 ? arg0.toString() : null,
            arg1: arg1 ? arg1.toString() : null,
            arg2: arg2 ? arg2.toString() : null,
            arg0_qstring: tryQString(arg0),
            arg1_qstring: tryQString(arg1),
            arg2_qstring: tryQString(arg2),
            arg0_inplace_qstring: tryQString(this.context.esp.add(4)),
            arg1_inplace_qstring: tryQString(this.context.esp.add(8)),
            path_hits: pathHits,
            caller: moduleFor(this.returnAddress),
            return_address: this.returnAddress.toString(),
            backtrace: backtrace(this.context),
            entry_bytes: bytes,
          });
        },
      });
      hooked.push({offset: offsetText, address: entry.toString(), entry_bytes: bytes});
      emit({event: 'hooked_candidate', offset: offsetText, address: entry.toString(), entry_bytes: bytes});
    } catch (error) {
      emit({event: 'hook_error', offset: offsetText, detail: String(error)});
    }
  }
  emit({
    event: 'probe_ready',
    hooked_count: hooked.length,
    hooked,
    qstring_helper: Boolean(qStringToUtf8),
    note: 'manual UI image send only; watch callers of candidate upload functions',
  });
} else {
  emit({event: 'error', detail: `unknown mode ${MODE}`});
}
