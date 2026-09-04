#@category eIM
#@description Dump selected function symbols, xrefs, and decompilation from a headless Ghidra project.

from ghidra.app.decompiler import DecompInterface
from java.io import FileOutputStream, OutputStreamWriter


def write_utf8(path, text):
    writer = OutputStreamWriter(FileOutputStream(path), "UTF-8")
    try:
        writer.write(text)
    finally:
        writer.close()


def function_at(address):
    manager = currentProgram.getFunctionManager()
    return manager.getFunctionAt(address) or manager.getFunctionContaining(address)


def main():
    args = getScriptArgs()
    if len(args) < 2:
        raise RuntimeError("usage: ghidra_dump_matches.py OUTPUT TOKEN[,TOKEN...]")
    output_path = args[0]
    tokens = [item.strip().lower() for item in args[1].split(",") if item.strip()]
    lines = [
        "program=" + currentProgram.getName(),
        "image_base=" + str(currentProgram.getImageBase()),
        "tokens=" + ",".join(tokens),
        "",
        "[symbols]",
    ]
    seen_functions = {}
    symbols = currentProgram.getSymbolTable().getAllSymbols(True)
    while symbols.hasNext():
        symbol = symbols.next()
        name = symbol.getName()
        lowered = name.lower()
        if not any(token in lowered for token in tokens):
            continue
        address = symbol.getAddress()
        lines.append("%s | %s | %s" % (address, symbol.getSymbolType(), name))
        function = function_at(address)
        if function:
            seen_functions[str(function.getEntryPoint())] = function

    functions = currentProgram.getFunctionManager().getFunctions(True)
    while functions.hasNext():
        function = functions.next()
        name = function.getName()
        if any(token in name.lower() for token in tokens):
            seen_functions[str(function.getEntryPoint())] = function

    lines.extend(["", "[functions]"])
    for key in sorted(seen_functions):
        function = seen_functions[key]
        try:
            prototype = function.getPrototypeString(True, True)
        except:
            prototype = function.getName()
        lines.append("%s | %s" % (function.getEntryPoint(), prototype))

    lines.extend(["", "[decompile]"])
    decompiler = DecompInterface()
    decompiler.openProgram(currentProgram)
    for key in sorted(seen_functions):
        function = seen_functions[key]
        lines.append("\n===== %s @ %s =====" % (function.getName(), function.getEntryPoint()))
        result = decompiler.decompileFunction(function, 180, monitor)
        if not result.decompileCompleted():
            lines.append("DECOMPILE_FAILED: " + result.getErrorMessage())
            continue
        decompiled = result.getDecompiledFunction()
        lines.append(decompiled.getC() if decompiled else "NO_DECOMPILED_FUNCTION")
    decompiler.dispose()
    write_utf8(output_path, "\n".join(lines))
    println("wrote=" + output_path)


main()
