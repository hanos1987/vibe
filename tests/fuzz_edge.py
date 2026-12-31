#!/usr/bin/env python3
"""Integer programs whose constants sit around 2^31, 2^32 and 2^63, where a constant stops fitting an instruction.

  python3 tests/fuzz_edge.py FIRST COUNT [path to vibec]

Each seed is a program of 8 functions with sums, differences, products, shifts, casts, array places and loops, called with
6 sets of numbers. It is built at the default level, with -O0, and every fourth one through C; all must print the same. A
program that differs is kept, and its path printed.
"""
import os, random, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIRST, COUNT = int(sys.argv[1]), int(sys.argv[2])
VIBEC = sys.argv[3] if len(sys.argv) > 3 else os.path.join(ROOT, "bin", "vibec")
E=[2**31,2**32,2**63,2**30,2**33,2**15,2**16,2**7,2**8,2**28,2**29]
W={'s64':(64,1),'u64':(64,0),'s32':(32,1),'u32':(32,0)}
def const(r,t):
    b,sg=W[t]; q=r.random()
    if q<.3: v=r.choice([0,1,2,3,4,5,7,8,9,10,16,24,31,100])
    else: v=r.choice(E)+r.choice([-2,-1,-1,0,0,0,1,1,2])
    if r.random()<.5: v=-v
    v&=2**b-1
    if sg and v>>(b-1): v-=2**b
    if t=='s64': return '(-9223372036854775807 - 1)' if v==-2**63 else f'({v})' if v>=0 else f'(0 - {-v})'
    return f'{t}({v})' if v>=0 else f'(-({t}({-v})))' if -v<2**31 else '(-(s32(2147483647)) - s32(1))'
def expr(r,t,V,d):
    q=r.random()
    if d==0 or q<.12: return r.choice(V[t]) if r.random()<.72 else const(r,t)
    if q<.2:
        o=r.choice([x for x in W if x!=t]); return f'{t}({expr(r,o,V,d-1)})'
    if q<.6: # sums and differences with a constant, the shape the passes move about
        a=expr(r,t,V,d-1); c=const(r,t); return f'({a} {r.choice("+-")} {c})' if r.random()<.8 else f'({c} {r.choice("+-")} {a})'
    if q<.68: return f'({expr(r,t,V,d-1)} << {t}({r.choice([0,1,2,3,4,30,31])}))'
    if q<.72: return f'({expr(r,t,V,d-1)} >> {t}({r.choice([0,1,2,3,4,30,31])}))'
    if q<.78: return f'({expr(r,t,V,d-1)} * {const(r,t)})'
    return f'({expr(r,t,V,d-1)} {r.choice("+-*&|^+-")} {expr(r,t,V,d-1)})'
def cond(r,V):
    t=r.choice(list(W)); return f'{expr(r,t,V,2)} {r.choice(["<","<=",">",">=","==","!="])} {const(r,t) if r.random()<.6 else expr(r,t,V,1)}'
def func(r,k):
    V={'s64':['p','q'],'u64':['w'],'s32':['a'],'u32':['c']}; o=[f'@ fn{k} (p s64, q s64, w u64, a s32, c u32, m *s64) s64 {{','  $~ h s64 = 1']; nv=0
    def body(ind,dep):
        nonlocal nv
        for _ in range(r.randint(2,4)):
            q=r.random(); I='  '*ind
            if q<.4:
                t=r.choice(list(W)); x=f'z{nv}'; nv+=1; o.append(f'{I}$ {x} {t} = {expr(r,t,V,3)}'); V[t].append(x); mine.append((t,x)); o.append(f'{I}h = (h * 31) + s64({x})')
            elif q<.6:
                c=r.choice([2**31,2**32,2**62,2**30,2**33,2**28,2**29,2**27])+r.choice([-1,0,1]); s=r.choice('+-'); b='-' if s=='+' else '+'
                i=r.choice(V['s64']); e=r.choice([0,1,2]); o.append(f'{I}h = (h * 7) + m[((({i} & 7) {s} {c}) {b} {c - e if s=='+' else c + e})]')
            elif q<.7: o.append(f'{I}m[(({r.choice(V["s64"])} & 7) + {r.randint(0,3)})] = {expr(r,"s64",V,2)}')
            elif q<.85 and dep:
                o.append(f'{I}? {cond(r,V)} {{'); sub(ind+1,dep-1); o.append(f'{I}}} : {{'); sub(ind+1,dep-1); o.append(f'{I}}}')
            elif dep:
                i=f'i{nv}'; nv+=1; lo=r.choice([0,1,3]); o.append(f'{I}* {i} {lo} {lo+r.randint(1,5)} {{'); V['s64'].append(i); mine.append(('s64',i)); 
                o.append(f'{I}  h = h + ({i} * {const(r,"s64")})'); 
                if r.random()<.5: o.append(f'{I}  h = h ^ (({i} {r.choice("+-")} {const(r,"s64")}) * {const(r,"s64")})')
                sub(ind+1,dep-1); o.append(f'{I}}}'); V['s64'].remove(i); mine.remove(('s64',i))
    mine=[]
    def sub(ind,dep):
        nonlocal mine
        old=mine; mine=[]; body(ind,dep)
        for t,x in mine: V[t].remove(x)
        mine=old
    body(1,2); o+=['  ^ h','}']; return o
def prog(seed):
    r=random.Random(seed); o=['<<"std.vibe"']; K=8
    for k in range(K): o+=func(r,k)
    o+=['@! () s64 {','  $~ m [16]s64']
    A=[(0,0,0,0,0),(1,-1,1,1,1),(5,-77,2**32-1,-5,4000000000),(-(2**31),2**31,2**31,2**31-1,2**31),(2**31-1,-(2**31)-1,2**64-1,-(2**31)+1,2**32-1),(2**62,-(2**62)-9,2**63,7,9)]
    sg=lambda v: f'(0 - {-v})' if v<0 else str(v)
    for k in range(K):
        for v in A:
            o+=['  * i 0 16 {','    m[i] = i * 4294967311','  }',f'  pnl(fn{k}({sg(v[0])}, {sg(v[1])}, u64({v[2]}), s32({sg(v[3])}), u32({v[4]}), &m[0]))','  pnl(m[3] ^ m[7])']
    return '\n'.join(o+['  ^ 0','}',''])


def go(src, out, *flags):
    p = subprocess.run([VIBEC, src, "-o", out, *flags], capture_output=True, text=True, timeout=120)
    if p.returncode:
        return ("does not build", p.returncode, p.stderr[:200])
    p = subprocess.run([out], capture_output=True, text=True, timeout=20)
    return (p.returncode, p.stdout)


bad = 0
with tempfile.TemporaryDirectory() as T:
    for seed in range(FIRST, FIRST + COUNT):
        src = os.path.join(T, "p.vibe")
        with open(src, "w") as fh:
            fh.write(prog(seed))
        runs = [go(src, T + "/a", "-O0"), go(src, T + "/b")]
        if seed % 4 == 0:
            runs.append(go(src, T + "/c", "--backend=c"))
        if runs[0][0] != 0 or any(x != runs[0] for x in runs):
            bad += 1
            fd, kept = tempfile.mkstemp(suffix=".vibe", prefix="edge%d-" % seed)
            with os.fdopen(fd, "w") as fh:
                fh.write(prog(seed))
            print("seed", seed, "differs", [x[0] for x in runs], kept, flush=True)
print("done", COUNT, "programs, bad=", bad)
