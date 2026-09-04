// @category eIM
// @description Find code references to symbols matching requested tokens.

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.symbol.Reference;
import ghidra.program.model.symbol.ReferenceIterator;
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

public class GhidraFindReferences extends GhidraScript {
    private static boolean matches(String value, List<String> tokens) {
        String lowered = value.toLowerCase(Locale.ROOT);
        for (String token : tokens) {
            if (lowered.contains(token)) return true;
        }
        return false;
    }

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 2) {
            throw new IllegalArgumentException("usage: GhidraFindReferences.java OUTPUT TOKEN [TOKEN ...]");
        }
        List<String> tokens = new ArrayList<>();
        for (int i = 1; i < args.length; i++) {
            for (String part : args[i].split(",")) {
                String token = part.trim().toLowerCase(Locale.ROOT);
                if (!token.isEmpty()) tokens.add(token);
            }
        }
        StringBuilder out = new StringBuilder();
        out.append("program=").append(currentProgram.getName()).append('\n');
        out.append("image_base=").append(currentProgram.getImageBase()).append('\n');
        out.append("tokens=").append(String.join(",", tokens)).append("\n\n");
        Map<String, Function> functions = new LinkedHashMap<>();
        // Also include external/import symbols: calls into eIMCommon are often
        // represented as external labels rather than direct local symbols.
        SymbolIterator symbols = currentProgram.getSymbolTable().getAllSymbols(true);
        while (symbols.hasNext()) {
            Symbol symbol = symbols.next();
            if (!matches(symbol.getName(), tokens)) continue;
            Address target = symbol.getAddress();
            out.append("SYMBOL ").append(target).append(" | ").append(symbol.getName()).append('\n');
            ReferenceIterator refs = currentProgram.getReferenceManager().getReferencesTo(target);
            while (refs.hasNext()) {
                Reference ref = refs.next();
                Function function = currentProgram.getFunctionManager().getFunctionContaining(ref.getFromAddress());
                out.append("  REF ").append(ref.getFromAddress()).append(" | ")
                    .append(ref.getReferenceType()).append(" | ")
                    .append(function == null ? "<no-function>" : function.getEntryPoint().toString())
                    .append('\n');
                if (function != null) functions.put(function.getEntryPoint().toString(), function);
            }
            out.append('\n');
        }
        SymbolIterator external = currentProgram.getSymbolTable().getExternalSymbols();
        while (external.hasNext()) {
            Symbol symbol = external.next();
            if (!matches(symbol.getName(), tokens)) continue;
            out.append("EXTERNAL ").append(symbol.getAddress()).append(" | ")
                .append(symbol.getName()).append('\n');
            ReferenceIterator refs = currentProgram.getReferenceManager().getReferencesTo(symbol.getAddress());
            while (refs.hasNext()) {
                Reference ref = refs.next();
                Function function = currentProgram.getFunctionManager().getFunctionContaining(ref.getFromAddress());
                out.append("  REF ").append(ref.getFromAddress()).append(" | ")
                    .append(ref.getReferenceType()).append(" | ")
                    .append(function == null ? "<no-function>" : function.getEntryPoint().toString())
                    .append('\n');
                if (function != null) functions.put(function.getEntryPoint().toString(), function);
            }
            out.append('\n');
        }
        out.append("[functions]\n");
        for (Function function : functions.values()) {
            out.append(function.getEntryPoint()).append(" | ")
                .append(function.getPrototypeString(true, true)).append('\n');
        }
        out.append("\n[decompile]\n");
        DecompInterface decompiler = new DecompInterface();
        decompiler.openProgram(currentProgram);
        try {
            for (Function function : functions.values()) {
                out.append("\n===== ").append(function.getName()).append(" @ ")
                    .append(function.getEntryPoint()).append(" =====\n");
                DecompileResults result = decompiler.decompileFunction(function, 240, monitor);
                if (result.decompileCompleted() && result.getDecompiledFunction() != null) {
                    out.append(result.getDecompiledFunction().getC()).append('\n');
                } else {
                    out.append("DECOMPILE_FAILED: ").append(result.getErrorMessage()).append('\n');
                }
            }
        } finally {
            decompiler.dispose();
        }
        try (BufferedWriter writer = new BufferedWriter(new OutputStreamWriter(
                new FileOutputStream(args[0]), StandardCharsets.UTF_8))) {
            writer.write(out.toString());
        }
        println("wrote=" + args[0]);
    }
}
