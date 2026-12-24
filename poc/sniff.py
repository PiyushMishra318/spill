"""POC 3: start Ambit and log what it writes to the serial port (pip install frida).

  python sniff.py [seconds]   -> sniff.log next to this file
"""
import sys
import time
from pathlib import Path

import frida

AMBIT = r"F:\Ambit\Ambit.exe"

JS = """
const k = Process.getModuleByName('kernelbase.dll');
const hook = (name, cb) => Interceptor.attach(k.getExportByName(name), cb);
const ports = {};
const hex = (p, n) => Array.from(new Uint8Array(p.readByteArray(Math.min(n, 2048))),
                                 b => b.toString(16).padStart(2, '0')).join('');
hook('CreateFileW', {
  onEnter(a) { this.name = a[0].readUtf16String(); },
  onLeave(h) {
    if (/COM\\d+$/i.test(this.name)) { ports[h.toString()] = this.name; send('open ' + this.name); }
    else delete ports[h.toString()];
  }
});
hook('SetCommState', { onEnter(a) { send('baud ' + a[1].add(4).readU32()); } });
hook('WriteFile', { onEnter(a) {
  const n = a[2].toInt32();
  if (ports[a[0].toString()] && n > 0) send('tx ' + n + ' ' + hex(a[1], n));
} });
hook('ReadFile', {
  onEnter(a) { this.ok = ports[a[0].toString()]; this.buf = a[1]; this.got = a[3]; },
  onLeave() {
    if (this.ok && !this.got.isNull() && this.got.readU32() > 0)
      send('rx ' + this.got.readU32() + ' ' + hex(this.buf, this.got.readU32()));
  }
});
"""

if __name__ == "__main__":
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 180
    log = open(Path(__file__).with_name("sniff.log"), "w", buffering=1)
    start = time.time()

    def on_message(msg, _data):
        log.write(f"{time.time() - start:8.3f} {msg.get('payload', msg)}\n")

    pid = frida.spawn(AMBIT)
    session = frida.attach(pid)
    script = session.create_script(JS)
    script.on("message", on_message)
    script.load()
    frida.resume(pid)
    time.sleep(seconds)
    session.detach()  # Ambit keeps running
