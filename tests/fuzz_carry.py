#!/usr/bin/env python3
"""Random loops that store and read near a counter: the default level must print what -O0 prints.

  python3 tests/fuzz_carry.py FIRST COUNT [path to vibec]

Each seed is a program of 40 functions with one loop each: every element type, steps up and down by one to three,
reads one or two turns behind, reads and stores under a condition, a second array that may overlap the first, loops
without turns, loops in loops, and ways out in the middle. It is for opt_carry.vibe, which keeps a stored value in a
register for the next turn. A program that differs is kept, and its path printed.
"""
import os, random, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIRST, COUNT = int(sys.argv[1]), int(sys.argv[2])
VIBEC = sys.argv[3] if len(sys.argv) > 3 else os.path.join(ROOT, "bin", "vibec")
T = ['s64', 'u64', 'f64', 'f32', 'u8', 's8', 's16', 'u16', 's32', 'u32']

def fn(r,k):
    t=r.choice(T+['s64']*4+['u8','s32']); fl=t[0]=='f'; step=r.choice([1,1,1,1,2,3,-1,-1,-2]); ptr=r.random()<.25
    off=lambda: r.choice([-step]*5+[0,step,-2*step,1,-1])
    other=r.random()<.3; T2=r.choice(T) if r.random()<.15 else t
    ix=lambda o: 'i' if o==0 else f'(i + {o})' if o>0 else f'(i - {-o})'
    rd=lambda p='p',o=None: (f'f64({p}[{ix(off() if o is None else o)}])' if fl else f's64({p}[{ix(off() if o is None else o)}])')
    zero='0.0' if fl else '0'; ty='f64' if fl else 's64'
    L=[]; so=r.choice([0,0,0,0,1,-1])
    def expr():
        q=r.random(); A=rd('q') if other and r.random()<.3 else rd()
        if fl: return r.choice([f'({A} * 0.5) + s',f'{A} + 1.25',f'({A} - {rd()}) * 0.75',A])
        return r.choice([f'{A} + i',f'({A} * 3) ^ s',f'{A} - {rd()}',f'{A} + {rd()}',A,f'({A} >> 1) + 5'])
    body=[]
    for _ in range(r.randint(0,3)):
        z=r.random()
        if z<.35: body.append(f's = s + {rd()}')
        elif z<.55: body.append(f'? (i & {r.choice([1,3])}) == 1 {{\n      s = {expr()}\n    }}')
        elif z<.62: body.append(f'? s == {r.choice(["1.25" if fl else "5","0.0" if fl else "17"])} {{\n      *>\n    }}' if step==1 and not ptr else f's = s + {zero}')
        elif z<.69: body.append(f'? s > {"900.5" if fl else "100000"} {{\n      *<\n    }}')
        elif z<.80: body.append(f'q[{ix(r.choice([0,1,-1]))}] = {t}({expr()})')
        else: body.append(f'x = {expr()}')
    st=f'p[{ix(so)}] = {t}({r.choice(["x",expr(),expr()])})'
    if r.random()<.12: st=f'? (i & 1) == 0 {{\n      {st}\n    }}'
    pos=r.randint(0,len(body)); body[pos:pos]=[f'x = {expr()}',st]
    if r.random()<.2: body.append(f'x = x + {"1.0" if fl else "1"}')
    if r.random()<.3: body.append(f's = s + {rd()}')
    B='\n    '.join(body)
    if step==1 and not ptr and r.random()<.6: loop=f'  * i i0 n {{\n    {B}\n  }}'
    else:
        B=B.replace('*>','s = s')
        op=f'i += {step}' if step>0 else f'i -= {-step}'; test='i < n' if step>0 else 'i >= n'
        early=r.random()<.12
        loop=f'  $~ i = i0\n  * {test} {{\n    {op+chr(10)+"    "+B if early else B+chr(10)+"    "+op}\n  }}'
    if r.random()<.25: loop=f'  * o 0 3 {{\n'+'\n'.join('  '+l for l in loop.split('\n'))+'\n  }'
    lo,hi=(4,r.choice([4,5,6,20,20,20])) if step>0 else (r.choice([20,20,20,5,3]),4)
    f=f'@ fn_{k} (p *{t}, q *{t}, i0 s64, n s64) {ty} {{\n  $~ s = {zero}\n  $~ x = {zero}\n{loop}\n  ^ s + x\n}}\n'
    alias=r.choice(['0','0','0','512','512','1','8','8'])
    call=f'  fill(m)\n  $ r{k} = fn_{k}(*{t}(&m[0]), *{t}(&m[{alias}]), {lo} + zero, {hi} + zero)\n  out({k}, {"r%d"%k if not fl else "bits(r%d)"%k}, m)\n'
    return f,call
def prog(seed):
    r=random.Random(seed); F=[fn(r,k) for k in range(40)]
    return '''<<"std.vibe"
$ zero s64 = 0
@ fill (m *u8) v {
  * i 0 1024 {
    m[i] = 0
  }
  * i 0 160 {
    m[i * 6] = u8((i * 37) + 11)
  }
}
@ bits (x f64) s64 {
  ? x != x {
    ^ -1
  }
  $~ y f64 = x
  ^ *s64(&y)'
}
@ out (k s64, r s64, m *u8) v {
  $~ h = r
  * i 0 1024 {
    h = (h * 31) + s64(m[i])
  }
  pn(k)
  ps(" ")
  pnl(h)
}
'''+''.join(f for f,_ in F)+'@! () s64 {\n  $ m = mm(4096)\n'+''.join(c for _,c in F)+'  ^ 0\n}\n'

def result(src, level, exe):
    c = subprocess.run([VIBEC, src, "-o", exe] + level, capture_output=True, text=True)
    if c.returncode:
        sys.exit("fuzz_carry: %s does not build: %s" % (src, c.stderr))
    r = subprocess.run([exe], capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout

d = tempfile.mkdtemp(prefix="fuzz-carry-")
bad = 0
for seed in range(FIRST, FIRST + COUNT):
    src = os.path.join(d, "s%d.vibe" % seed)
    with open(src, "w") as f:
        f.write(prog(seed))
    if result(src, ["-O0"], os.path.join(d, "a")) != result(src, [], os.path.join(d, "b")):
        bad += 1
        print("differs:", src)
    else:
        os.unlink(src)
for x in ("a", "b"):
    if os.path.exists(os.path.join(d, x)):
        os.unlink(os.path.join(d, x))
if not bad:
    os.rmdir(d)
print("done", COUNT, "programs, bad=", bad)
sys.exit(bad != 0)
