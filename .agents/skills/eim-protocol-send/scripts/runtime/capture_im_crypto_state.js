'use strict';

// Version 8.16.020 exposes a trivial getter for the process-lifetime IM AES
// state. This probe only reads the current QByteArray key and expanded keys.
const CRYPTO_GETTER_OFFSET = 0x30e280;
const AES128_KEY_SIZE = 16;
const AES128_ROUND_KEYS_SIZE = 176;
const AES_ROUND_KEYS_OFFSET = 0x204;
const eim = Process.getModuleByName('eIM.exe');

function qByteArray(object) {
  const dataObject = object.readPointer();
  const size = dataObject.add(4).readS32();
  const offset = dataObject.add(12).readS32();
  if (size < 0 || size > 4096 || offset < 0 || offset > 4096) {
    throw new Error(`invalid QByteArray layout: size=${size} offset=${offset}`);
  }
  return {address: dataObject.add(offset), size};
}

const getter = eim.base.add(CRYPTO_GETTER_OFFSET);
if (getter.readU8() !== 0xa1 || getter.add(5).readU8() !== 0xc3) {
  throw new Error('IM crypto getter signature does not match client 8.16.020');
}
const singletonSlot = ptr(getter.add(1).readU32());
const state = singletonSlot.readPointer();
if (state.isNull()) throw new Error('IM crypto state is not initialized');
const key = qByteArray(state);
if (key.size !== AES128_KEY_SIZE) throw new Error(`unexpected IM AES key length: ${key.size}`);

send({
  event: 'im_crypto_state',
  read_only: true,
  module: {name: eim.name, base: eim.base.toString(), size: eim.size},
  getter_offset: `0x${CRYPTO_GETTER_OFFSET.toString(16)}`,
  singleton_slot: singletonSlot.toString(),
  state_pointer: state.toString(),
  capture_kind: 'aes128-key',
}, key.address.readByteArray(key.size));

send({
  event: 'im_crypto_state',
  read_only: true,
  state_pointer: state.toString(),
  state_offset: `0x${AES_ROUND_KEYS_OFFSET.toString(16)}`,
  capture_kind: 'aes128-round-keys',
}, state.add(AES_ROUND_KEYS_OFFSET).readByteArray(AES128_ROUND_KEYS_SIZE));
