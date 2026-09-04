'use strict';

// Observe target eIM calls without changing arguments or return values. eIM is
// currently x86, so C++ member functions receive `this` in ECX.
const wanted = [
  'senddatatoserver',
  'buildsendmsgreq',
  'parsejson@sendmsg',
  'hton@sendmsg',
];
const hooked = new Set();

function matches(name) {
  const lowered = name.toLowerCase();
  return wanted.some((item) => lowered.includes(item));
}

function moduleWanted(name) {
  const lowered = name.toLowerCase();
  return lowered === 'eimcommon.dll' || lowered === 'eimcore.dll';
}

function summarizePointer(pointer) {
  if (!pointer || pointer.isNull()) return null;
  return pointer.toString();
}

function hookExport(module, exp) {
  const key = module.name + '!' + exp.address;
  if (hooked.has(key)) return;
  hooked.add(key);
  Interceptor.attach(exp.address, {
    onEnter(args) {
      // Do not mutate memory. QJsonObject is passed as a reference in these
      // C++ methods; the pointer is emitted for static-layout correlation.
      send({
        event: 'call',
        module: module.name,
        symbol: exp.name,
        address: exp.address.toString(),
        pointer_size: Process.pointerSize,
        this_pointer: summarizePointer(this.context.ecx),
        arg0: summarizePointer(args[0]),
        arg1: summarizePointer(args[1]),
        arg2: summarizePointer(args[2]),
        at: new Date().toISOString(),
      });
    },
  });
  send({event: 'hooked', module: module.name, symbol: exp.name, address: exp.address.toString()});
}

function inspectModule(module) {
  if (!moduleWanted(module.name)) return;
  const candidates = module.enumerateExports().filter((exp) => matches(exp.name));
  send({
    event: 'candidates',
    module: module.name,
    candidates: candidates.map((exp) => ({name: exp.name, type: exp.type, address: exp.address.toString()})),
  });
  candidates.forEach((exp) => hookExport(module, exp));
}

if (typeof Process.attachModuleObserver === 'function') {
  Process.attachModuleObserver({onAdded(module) { inspectModule(module); }});
}
Process.enumerateModules().forEach(inspectModule);
