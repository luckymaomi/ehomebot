'use strict';

// This probe only reads a narrow executable-code window after resolving the
// return addresses already recorded by capture_sendmsg_runtime.py. It never
// reads the SENDMSG object, arguments, sockets, or network buffers.
const callsites = __CALLSITES__;
const eim = Process.getModuleByName('eIM.exe');
const common = Process.getModuleByName('eIMCommon.dll');

function moduleFor(address) {
  const module = Process.findModuleByAddress(address);
  if (!module) return null;
  return {name: module.name, base: module.base.toString(), offset: address.sub(module.base).toString()};
}

function instructionAt(address) {
  try {
    const instruction = Instruction.parse(address);
    return {
      address: instruction.address.toString(),
      size: instruction.size,
      text: instruction.toString(),
      module: moduleFor(instruction.address),
    };
  } catch (error) {
    return {address: address.toString(), error: String(error), module: moduleFor(address)};
  }
}

function branchTarget(address, instruction) {
  try {
    const opcode = address.readU8();
    if ((opcode === 0xe8 || opcode === 0xe9) && instruction.size === 5) {
      const target = address.add(5).add(address.add(1).readS32());
      return {
        kind: opcode === 0xe8 ? 'relative_call' : 'relative_jump',
        address: target.toString(),
        module: moduleFor(target),
      };
    }
    if (opcode === 0xff && (address.add(1).readU8() === 0x15 || address.add(1).readU8() === 0x25) && instruction.size === 6) {
      const slot = ptr(address.add(2).readU32());
      const target = slot.readPointer();
      return {
        kind: address.add(1).readU8() === 0x15 ? 'indirect_absolute_call' : 'indirect_absolute_jump',
        import_slot: slot.toString(),
        address: target.toString(),
        module: moduleFor(target),
      };
    }
  } catch (_) {
    // The disassembly itself remains useful when an import slot is unavailable.
  }
  return null;
}

function targetInstructions(target) {
  if (!target || !target.module || !target.address) return [];
  const name = target.module.name.toLowerCase();
  if (name !== 'eim.exe' && name !== 'eimcommon.dll' && name !== 'eimcore.dll') return [];
  const trace = [];
  const visited = new Set();
  let cursor = ptr(target.address);
  for (let depth = 0; depth < 8; depth++) {
    if (visited.has(cursor.toString())) break;
    visited.add(cursor.toString());
    const item = instructionAt(cursor);
    trace.push(item);
    if (item.error || !item.text.toLowerCase().startsWith('jmp ')) {
      return trace.concat(followingInstructions(cursor.add(item.size), 15));
    }
    try {
      const branch = branchTarget(cursor, Instruction.parse(cursor));
      item.target = branch;
      if (!branch || !branch.address || !branch.module) return trace;
      const targetName = branch.module.name.toLowerCase();
      if (targetName !== 'eim.exe' && targetName !== 'eimcommon.dll' && targetName !== 'eimcore.dll') return trace;
      cursor = ptr(branch.address);
    } catch (_) {
      return trace;
    }
  }
  return trace;
}

function functionEntryPattern(address) {
  try {
    if (address.readU8() !== 0x55) return null;
    if (address.add(1).readU8() === 0x8b && address.add(2).readU8() === 0xec) {
      return {kind: 'frame_pointer', frame_displacement: 0};
    }
    if (
      address.add(1).readU8() === 0x8d &&
      address.add(2).readU8() === 0xac &&
      address.add(3).readU8() === 0x24
    ) {
      const displacement = address.add(4).readS32();
      if (displacement < 0 && displacement >= -0x100000) {
        return {kind: 'large_stack_frame', frame_displacement: displacement};
      }
    }
  } catch (_) {
    return null;
  }
  return null;
}

function functionEntryCandidates(returnAddress) {
  const candidates = [];
  for (let distance = 3; distance <= 0x4000 && candidates.length < 8; distance++) {
    const address = returnAddress.sub(distance);
    try {
      const pattern = functionEntryPattern(address);
      if (!pattern) continue;
      candidates.push({
        address: address.toString(),
        module: moduleFor(address),
        distance_from_return: distance,
        entry_pattern: pattern,
        instructions: followingInstructions(address, 12),
      });
    } catch (_) {
      // Ignore unreadable offsets while approaching the module boundary.
    }
  }
  return candidates;
}

function precedingCalls(returnAddress) {
  const candidates = [];
  for (let distance = 1; distance <= 16; distance++) {
    const address = returnAddress.sub(distance);
    try {
      const instruction = Instruction.parse(address);
      if (instruction.address.add(instruction.size).equals(returnAddress) && instruction.mnemonic === 'call') {
        const item = instructionAt(address);
        item.target = branchTarget(address, instruction);
        item.target_instructions = targetInstructions(item.target);
        candidates.push(item);
      }
    } catch (_) {
      // Most byte offsets are not instruction boundaries.
    }
  }
  return candidates;
}

function followingInstructions(returnAddress, limit = 32) {
  const instructions = [];
  let cursor = returnAddress;
  for (let index = 0; index < limit; index++) {
    const item = instructionAt(cursor);
    instructions.push(item);
    if (item.error) break;
    if (item.text.toLowerCase().startsWith('call ')) {
      try {
        item.target = branchTarget(cursor, Instruction.parse(cursor));
      } catch (_) {
        item.target = null;
      }
    }
    if (item.text === 'ret' || item.text.startsWith('ret ')) break;
    cursor = cursor.add(item.size);
  }
  return instructions;
}

const exportNames = [
  '?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z',
  '?hton@SENDMSG@@QAEXXZ',
];
const exports = {};
for (const name of exportNames) {
  const address = common.findExportByName(name);
  exports[name] = address ? {address: address.toString(), module: moduleFor(address)} : null;
}

send({
  event: 'sendmsg_callsite',
  read_only: true,
  modules: {
    eIM: {base: eim.base.toString(), size: eim.size},
    eIMCommon: {base: common.base.toString(), size: common.size},
  },
  exports,
  callsites: callsites.map((callsite) => {
    const returnAddress = eim.base.add(ptr(callsite.return_offset));
    return {
      function: callsite.function,
      return_offset: callsite.return_offset,
      return_address: returnAddress.toString(),
      preceding_calls: precedingCalls(returnAddress),
      function_entry_candidates: functionEntryCandidates(returnAddress),
      following_instructions: followingInstructions(returnAddress),
    };
  }),
});
