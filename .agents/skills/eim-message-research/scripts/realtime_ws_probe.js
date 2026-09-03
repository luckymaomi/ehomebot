'use strict';

// Observe transport metadata only. Do not change arguments or read payloads
// into the host process; the bounded hash is computed inside eIM's process.
const seen = new Set();
const hooked = new Set();

function emit(direction, entry, opcode, length, pointer) {
  try {
    if (!pointer || pointer.isNull() || length <= 0 || length > 262144) return;
    const bytes = new Uint8Array(Memory.readByteArray(pointer, Math.min(length, 64)));
    let digest = 2166136261;
    for (const value of bytes) digest = Math.imul(digest ^ value, 16777619) >>> 0;
    const key = direction + ':' + entry + ':' + opcode + ':' + length + ':' + digest;
    if (seen.has(key)) return;
    seen.add(key);
    send({
      event: 'transport',
      direction,
      entry,
      opcode,
      length,
      prefix_hash: digest.toString(16).padStart(8, '0'),
      at: new Date().toISOString(),
    });
  } catch (_) {}
}

function hook(module, exportName, callbacks) {
  try {
    const address = module.findExportByName(exportName);
    if (!address) return;
    const key = address.toString();
    if (hooked.has(key)) return;
    hooked.add(key);
    Interceptor.attach(address, callbacks);
    send({event: 'hooked', module: module.name, export: exportName});
  } catch (_) {}
}

function hookModule(module) {
  const name = module.name.toLowerCase();
  if (name === 'websocket_mg.dll') {
    // websocket_mg follows the civetweb ABI: (connection, opcode, data, length).
    hook(module, 'mg_send_websocket_frame', {
      onEnter(args) {
        emit('out', 'mg_send_websocket_frame', args[1].toInt32(), args[3].toInt32(), args[2]);
      },
    });
  }
  if (name !== 'ws2_32.dll') return;

  // Generic synchronous sends cover builds that do not expose the websocket helper.
  for (const exportName of ['send', 'sendto']) {
    hook(module, exportName, {
      onEnter(args) {
        this.buffer = args[1];
        this.length = args[2].toInt32();
      },
      onLeave(retval) {
        const sent = retval.toInt32();
        if (sent > 0) emit('out', exportName, -1, Math.min(sent, this.length), this.buffer);
      },
    });
  }

  // Synchronous receives expose the actual byte count directly.
  for (const exportName of ['recv', 'recvfrom']) {
    hook(module, exportName, {
      onEnter(args) {
        this.buffer = args[1];
        this.length = args[2].toInt32();
      },
      onLeave(retval) {
        const received = retval.toInt32();
        if (received > 0) emit('in', exportName, -1, Math.min(received, this.length), this.buffer);
      },
    });
  }

  // WSARecv is used by some websocket_mg builds. WSABUF is {len, buf} on x86.
  for (const exportName of ['WSARecv', 'WSARecvFrom']) {
    hook(module, exportName, {
      onEnter(args) {
        this.buffers = args[1];
        this.count = Math.min(args[2].toInt32(), 8);
        this.received = args[3];
      },
      onLeave(retval) {
        if (retval.toInt32() !== 0 || !this.buffers || this.buffers.isNull()) return;
        let remaining = this.received && !this.received.isNull() ? this.received.readU32() : 0;
        for (let index = 0; index < this.count && remaining > 0; index += 1) {
          const item = this.buffers.add(index * 8);
          const capacity = item.readU32();
          const pointer = item.add(4).readPointer();
          const length = Math.min(capacity, remaining);
          emit('in', exportName, -1, length, pointer);
          remaining -= length;
        }
      },
    });
  }

  // WSASend uses the same x86 WSABUF layout as WSARecv.
  for (const exportName of ['WSASend', 'WSASendTo']) {
    hook(module, exportName, {
      onEnter(args) {
        this.buffers = args[1];
        this.count = Math.min(args[2].toInt32(), 8);
        this.sent = args[3];
      },
      onLeave(retval) {
        if (retval.toInt32() !== 0 || !this.buffers || this.buffers.isNull()) return;
        let remaining = this.sent && !this.sent.isNull() ? this.sent.readU32() : 0;
        for (let index = 0; index < this.count && remaining > 0; index += 1) {
          const item = this.buffers.add(index * 8);
          const capacity = item.readU32();
          const pointer = item.add(4).readPointer();
          const length = Math.min(capacity, remaining);
          emit('out', exportName, -1, length, pointer);
          remaining -= length;
        }
      },
    });
  }
}

// websocket_mg may be loaded only after eIM login; observe both existing and future modules.
try {
  Process.attachModuleObserver({onAdded(module) { hookModule(module); }});
} catch (_) {}
for (const module of Process.enumerateModulesSync()) hookModule(module);

rpc.exports = { stop() { return 'ok'; } };
