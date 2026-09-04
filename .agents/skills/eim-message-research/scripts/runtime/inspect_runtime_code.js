'use strict';

// Read-only disassembly for module-relative addresses already established by
// runtime traces. No object, argument, or network memory is inspected.
const moduleName = __MODULE_NAME__;
const offsets = __OFFSETS__;
const instructionLimit = __INSTRUCTION_LIMIT__;
const targetModule = Process.getModuleByName(moduleName);

function moduleFor(address) {
  const module = Process.findModuleByAddress(address);
  if (!module) return null;
  return {name: module.name, base: module.base.toString(), offset: address.sub(module.base).toString()};
}

function symbolFor(address) {
  try {
    const symbol = DebugSymbol.fromAddress(address);
    if (!symbol) return null;
    return {
      name: symbol.name || null,
      module_name: symbol.moduleName || null,
      address: symbol.address ? symbol.address.toString() : null,
    };
  } catch (_) {
    return null;
  }
}

function branchTarget(instruction) {
  const operands = instruction.operands || [];
  try {
    if (operands.length > 0 && operands[0].type === 'imm') {
      const address = ptr(operands[0].value);
      return {kind: 'direct', address: address.toString(), module: moduleFor(address), symbol: symbolFor(address)};
    }
    const address = instruction.address;
    if (
      address.readU8() === 0xff &&
      (address.add(1).readU8() === 0x15 || address.add(1).readU8() === 0x25) &&
      instruction.size === 6
    ) {
      const slot = ptr(address.add(2).readU32());
      const target = slot.readPointer();
      return {
        kind: address.add(1).readU8() === 0x15 ? 'indirect_absolute_call' : 'indirect_absolute_jump',
        import_slot: slot.toString(),
        address: target.toString(),
        module: moduleFor(target),
        symbol: symbolFor(target),
      };
    }
  } catch (_) {
    return null;
  }
  return null;
}

function entryPattern(address) {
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

function entryCandidates(address) {
  const candidates = [];
  for (let distance = 0; distance <= 0x4000 && candidates.length < 8; distance++) {
    const candidate = address.sub(distance);
    const pattern = entryPattern(candidate);
    if (!pattern) continue;
    candidates.push({
      address: candidate.toString(),
      module: moduleFor(candidate),
      distance_from_requested_offset: distance,
      entry_pattern: pattern,
    });
  }
  return candidates;
}

function inspect(offset) {
  if (offset < 0 || offset >= targetModule.size) {
    return {offset: `0x${offset.toString(16)}`, error: 'offset_outside_module'};
  }
  const start = targetModule.base.add(offset);
  const instructions = [];
  let cursor = start;
  for (let index = 0; index < instructionLimit; index++) {
    try {
      const instruction = Instruction.parse(cursor);
      const item = {
        address: instruction.address.toString(),
        module: moduleFor(instruction.address),
        size: instruction.size,
        mnemonic: instruction.mnemonic,
        text: instruction.toString(),
      };
      if (instruction.mnemonic === 'call' || instruction.mnemonic.startsWith('j')) {
        item.target = branchTarget(instruction);
      }
      instructions.push(item);
      cursor = cursor.add(instruction.size);
      if (instruction.mnemonic === 'ret' || instruction.mnemonic === 'retf') break;
    } catch (error) {
      instructions.push({address: cursor.toString(), module: moduleFor(cursor), error: String(error)});
      break;
    }
  }
  return {
    offset: `0x${offset.toString(16)}`,
    address: start.toString(),
    function_entry_candidates: entryCandidates(start),
    instructions,
  };
}

send({
  event: 'runtime_code',
  read_only: true,
  module: {name: targetModule.name, base: targetModule.base.toString(), size: targetModule.size},
  regions: offsets.map(inspect),
});
