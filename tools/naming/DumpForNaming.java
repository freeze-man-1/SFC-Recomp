// Dumps decompiled C, callers, callees and referenced strings for a list of function addresses,
// one JSON object per line, for naming functions outside Ghidra.
// Args: <address list file, one hex address per line> <output .jsonl>
// @category PS2Recomp

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Data;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.listing.InstructionIterator;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.symbol.Reference;

import java.io.BufferedReader;
import java.io.FileReader;
import java.io.PrintWriter;
import java.nio.charset.Charset;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

public class DumpForNaming extends GhidraScript {

    private static String js(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            switch (c) {
                case '"': b.append("\\\""); break;
                case '\\': b.append("\\\\"); break;
                case '\n': b.append("\\n"); break;
                case '\r': break;
                case '\t': b.append("  "); break;
                default:
                    if (c < 0x20) b.append(String.format("\\u%04x", (int) c)); else b.append(c);
            }
        }
        return b.append('"').toString();
    }

    private static String jarr(Set<String> xs) {
        List<String> o = new ArrayList<>();
        for (String x : xs) o.add(js(x));
        return "[" + String.join(",", o) + "]";
    }

    // Reads a NUL-terminated ASCII or Shift-JIS string of at least 4 bytes, or null.
    private String readString(Address a) {
        Memory m = currentProgram.getMemory();
        byte[] buf = new byte[160];
        int n = 0;
        try {
            for (; n < buf.length; n++) {
                byte v = m.getByte(a.add(n));
                if (v == 0) break;
                int u = v & 0xff;
                if (u < 0x20 && u != 0x0a && u != 0x09) return null;
                buf[n] = v;
            }
        } catch (Exception e) {
            return null;
        }
        if (n < 4) return null;
        String s = new String(buf, 0, n, Charset.forName("Shift_JIS"));
        if (s.indexOf('�') >= 0) return null;
        return s;
    }

    @Override
    protected void run() throws Exception {
        String[] args = getScriptArgs();
        DecompInterface dec = new DecompInterface();
        dec.openProgram(currentProgram);
        int done = 0;
        try (BufferedReader in = new BufferedReader(new FileReader(args[0]));
             PrintWriter out = new PrintWriter(args[1], "UTF-8")) {
            String line;
            while ((line = in.readLine()) != null) {
                line = line.trim();
                if (line.isEmpty()) continue;
                if (monitor.isCancelled()) break;
                Address a = toAddr(Long.parseLong(line.replace("0x", ""), 16));
                Function f = getFunctionAt(a);
                boolean created = false;
                if (f == null) {
                    Function c = getFunctionContaining(a);
                    if (c != null && c.getEntryPoint().equals(a)) f = c;
                }
                if (f == null) {
                    try { f = createFunction(a, null); created = f != null; } catch (Exception e) { f = null; }
                }
                StringBuilder o = new StringBuilder("{");
                o.append("\"address\":").append(js(line));
                if (f == null) {
                    out.println(o.append(",\"error\":\"no function\"}"));
                    continue;
                }
                Set<String> callers = new LinkedHashSet<>();
                for (Function c : f.getCallingFunctions(monitor)) callers.add(c.getEntryPoint().toString());
                Set<String> callees = new LinkedHashSet<>();
                for (Function c : f.getCalledFunctions(monitor)) callees.add(c.getEntryPoint().toString());
                Set<String> strs = new LinkedHashSet<>();
                InstructionIterator it = currentProgram.getListing().getInstructions(f.getBody(), true);
                while (it.hasNext()) {
                    Instruction ins = it.next();
                    for (Reference r : ins.getReferencesFrom()) {
                        if (!r.getReferenceType().isData()) continue;
                        Data d = getDataAt(r.getToAddress());
                        String s = null;
                        if (d != null && d.hasStringValue()) s = String.valueOf(d.getValue());
                        if (s == null) s = readString(r.getToAddress());
                        if (s != null && strs.size() < 40) strs.add(s);
                    }
                }
                String c = "";
                DecompileResults res = dec.decompileFunction(f, 60, monitor);
                if (res != null && res.decompileCompleted()) c = res.getDecompiledFunction().getC();
                else c = "/* decompile failed: " + (res == null ? "null" : res.getErrorMessage()) + " */";
                if (c.length() > 24000) c = c.substring(0, 24000) + "\n/* ... truncated ... */";
                o.append(",\"ghidra_entry\":").append(js(f.getEntryPoint().toString()));
                o.append(",\"created\":").append(created);
                o.append(",\"size\":").append(f.getBody().getNumAddresses());
                o.append(",\"callers\":").append(jarr(callers));
                o.append(",\"callees\":").append(jarr(callees));
                o.append(",\"strings\":").append(jarr(strs));
                o.append(",\"c\":").append(js(c));
                out.println(o.append('}'));
                if (++done % 200 == 0) println("dumped " + done);
            }
        }
        dec.dispose();
        println("done " + done);
    }
}
