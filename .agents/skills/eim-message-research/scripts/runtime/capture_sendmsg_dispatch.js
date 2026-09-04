'use strict';

// The entry offset is derived from a prior, read-only callsite analysis. This
// probe observes only code-flow and socket metadata: no SENDMSG fields, args,
// packet bytes, or socket buffers are read or persisted.
const entryOffset = __ENTRY_OFFSET__;
const eim = Process.getModuleByName('eIM.exe');
const ws2 = Process.getModuleByName('WS2_32.dll');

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

const entry = eim.base.add(ptr(entryOffset));
send({event: 'hooked_builder', entry: entry.toString(), module: moduleFor(entry), read_only: true});
Interceptor.attach(entry, {
  onEnter() {
    this.callerAddress = this.returnAddress;
    send({
      event: 'sendmsg_builder',
      phase: 'enter',
      at: new Date().toISOString(),
      entry: entry.toString(),
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
      backtrace: backtrace(this.context),
    });
  },
  onLeave() {
    send({
      event: 'sendmsg_builder',
      phase: 'leave',
      at: new Date().toISOString(),
      entry: entry.toString(),
      return_address: this.callerAddress.toString(),
      caller: moduleFor(this.callerAddress),
    });
  },
});

const wsasendAddress = ws2.findExportByName('WSASend');
if (wsasendAddress) {
  send({event: 'hooked_network', function: 'WSASend', address: wsasendAddress.toString(), read_only: true});
  Interceptor.attach(wsasendAddress, {
    onEnter(args) {
      this.at = new Date().toISOString();
      this.socket = args[0];
      this.byteCount = args[3];
      this.details = wsabufLengths(args[1], args[2].toUInt32());
      this.peer = peerAddress(args[0]);
      this.caller = moduleFor(this.returnAddress);
      this.trace = backtrace(this.context);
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
        ...this.details,
      });
    },
  });
}
