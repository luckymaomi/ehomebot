// Dump selected function symbols and decompilation from a headless Ghidra project.
// @category eIM
// @description Dump selected eIM symbols, entry addresses, and decompiled source.

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionIterator;
import ghidra.program.model.symbol.Symbol;
import ghidra.program.model.symbol.SymbolIterator;

import java.io.BufferedWriter;
import java.io.FileOutputStream;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

public class GhidraDumpMatches extends GhidraScript {
    private static boolean matches(String value, List<String> tokens) {
        String lowered = value.toLowerCase(Locale.ROOT);
        for (String token : tokens) {
            if (lowered.contains(token)) {
                return true;
            }
        }
        return false;
    }

    private Function functionAt(Symbol symbol) {
        Function function = currentProgram.getFunctionManager().getFunctionAt(symbol.getAddress());
        return function != null ? function : currentProgram.getFunctionManager().getFunctionContaining(symbol.getAddress());
    }

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 2) {
            throw new IllegalArgumentException("usage: GhidraDumpMatches.java OUTPUT TOKEN [TOKEN ...]");
        }
        List<String> tokens = new ArrayList<>();
        for (int index = 1; index < args.length; index++) {
            for (String item : args[index].split(",")) {
                String token = item.trim().toLowerCase(Locale.ROOT);
                if (!token.isEmpty()) {
                    tokens.add(token);
                }
            }
        }
        StringBuilder output = new StringBuilder();
        output.append("program=").append(currentProgram.getName()).append('\n');
        output.append("image_base=").append(currentProgram.getImageBase()).append("\n\n[symbols]\n");
        Map<String, Function> functions = new LinkedHashMap<>();
        SymbolIterator symbols = currentProgram.getSymbolTable().getAllSymbols(true);
        while (symbols.hasNext()) {
            Symbol symbol = symbols.next();
            if (!matches(symbol.getName(), tokens)) {
                continue;
            }
            output.append(symbol.getAddress()).append(" | ").append(symbol.getSymbolType()).append(" | ")
                .append(symbol.getName()).append('\n');
            Function function = functionAt(symbol);
            if (function != null) {
                functions.put(function.getEntryPoint().toString(), function);
            }
        }
        FunctionIterator allFunctions = currentProgram.getFunctionManager().getFunctions(true);
        while (allFunctions.hasNext()) {
            Function function = allFunctions.next();
            if (matches(function.getName(), tokens)) {
                functions.put(function.getEntryPoint().toString(), function);
            }
        }
        output.append("\n[functions]\n");
        for (Function function : functions.values()) {
            output.append(function.getEntryPoint()).append(" | ")
                .append(function.getPrototypeString(true, true)).append('\n');
        }
        output.append("\n[decompile]\n");
        DecompInterface decompiler = new DecompInterface();
        decompiler.openProgram(currentProgram);
        try {
            for (Function function : functions.values()) {
                output.append("\n===== ").append(function.getName()).append(" @ ")
                    .append(function.getEntryPoint()).append(" =====\n");
                DecompileResults result = decompiler.decompileFunction(function, 180, monitor);
                if (!result.decompileCompleted()) {
                    output.append("DECOMPILE_FAILED: ").append(result.getErrorMessage()).append('\n');
                } else if (result.getDecompiledFunction() != null) {
                    output.append(result.getDecompiledFunction().getC()).append('\n');
                } else {
                    output.append("NO_DECOMPILED_FUNCTION\n");
                }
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
