// Disassemble and decompile known runtime addresses in a raw module-memory dump.
// @category eIM
// @description Decompile known addresses from a Frida-exported eIM runtime module.

import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.listing.InstructionIterator;

import java.io.BufferedWriter;
import java.io.FileOutputStream;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;

public class GhidraDumpAddresses extends GhidraScript {
    private static long parseRuntimeAddress(String value) {
        String normalized = value.toLowerCase().replace("0x", "");
        return Long.parseUnsignedLong(normalized, 16);
    }

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 2) {
            throw new IllegalArgumentException("usage: GhidraDumpAddresses.java OUTPUT ADDRESS [ADDRESS ...]");
        }
        StringBuilder output = new StringBuilder();
        output.append("program=").append(currentProgram.getName()).append('\n');
        output.append("image_base=").append(currentProgram.getImageBase()).append("\n\n");
        DecompInterface decompiler = new DecompInterface();
        decompiler.openProgram(currentProgram);
        try {
            for (int index = 1; index < args.length; index++) {
                Address address = currentProgram.getAddressFactory().getDefaultAddressSpace().getAddress(parseRuntimeAddress(args[index]));
                output.append("===== ").append(address).append(" =====\n");
                DisassembleCommand disassemble = new DisassembleCommand(address, null, true);
                if (!disassemble.applyTo(currentProgram, monitor)) {
                    output.append("DISASSEMBLE_FAILED\n\n");
                    continue;
                }
                Function function = currentProgram.getFunctionManager().getFunctionAt(address);
                if (function == null) {
                    function = createFunction(address, null);
                }
                if (function == null) {
                    output.append("CREATE_FUNCTION_FAILED\n\n");
                    continue;
                }
                output.append("prototype=").append(function.getPrototypeString(true, true)).append('\n');
                output.append("[instructions]\n");
                InstructionIterator instructions = currentProgram.getListing().getInstructions(function.getBody(), true);
                int count = 0;
                while (instructions.hasNext() && count++ < 2500) {
                    Instruction instruction = instructions.next();
                    output.append(instruction.getAddress()).append("  ").append(instruction).append('\n');
                }
                output.append("[decompile]\n");
                DecompileResults result = decompiler.decompileFunction(function, 240, monitor);
                if (result.decompileCompleted() && result.getDecompiledFunction() != null) {
                    output.append(result.getDecompiledFunction().getC()).append('\n');
                } else {
                    output.append("DECOMPILE_FAILED: ").append(result.getErrorMessage()).append('\n');
                }
                output.append('\n');
            }
        } finally {
            decompiler.dispose();
        }
        try (BufferedWriter writer = new BufferedWriter(new OutputStreamWriter(
            new FileOutputStream(args[0]), StandardCharsets.UTF_8))) {
            writer.write(output.toString());
        }
        println("wrote=" + args[0]);
    }
}
