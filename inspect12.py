"""Caihong Ubuntu HW1.2.1: read-only preflight, no writes to partitions or settings."""
from pathlib import Path
import os,sys,subprocess,struct,zlib,time,stat
def check(ok,why):
    if not ok: raise ValueError(why)
def run(*args):
    try:
        p=subprocess.run(args,capture_output=True,text=True,timeout=10,env=dict(os.environ,LC_ALL='C',PATH='/usr/sbin:/usr/bin:/sbin:/bin'))
        return (p.stdout or p.stderr).strip()
    except (OSError,subprocess.TimeoutExpired):
        return 'unavailable'
def clock():
    print('=== CLOCK ===',time.strftime('%F %T %Z'))
    print(run('timedatectl','show','-p','Timezone','-p','NTPSynchronized','-p','NTP'))
    print('chrony',run('systemctl','is-enabled','chrony'),run('systemctl','is-active','chrony'))
    for l in run('chronyc','-n','tracking').splitlines():
        if l.startswith(('Stratum','Ref time','System time','Leap status','506')): print(l)
    for l in run('chronyc','-n','sources').splitlines():
        f=l.split()
        if f and f[0].startswith(('^','#','=')):print(f[0],*f[2:6])
    print('NTS bootstrap',Path('/etc/chrony/nts-bootstrap-ubuntu.crt').is_file())
    for d in Path('/sys/class/rtc').glob('rtc*'):
        print(d.name,*[f.name+'='+f.read_text().strip() for f in (d/n for n in ('name','date','time','hctosys')) if f.is_file()])
    print('saved clock',run('dpkg-query','-W','fake-hwclock'))
    lines=run('journalctl','-b','-u','chrony','--no-pager','-o','cat','-n','80').lower()
    print('log counts', {w:lines.count(w) for w in ['selected source','clock was stepped','certificate','unreachable','failed','offline']})
import hashlib
def read_at(f,pos,size):
    f.seek(pos)
    raw=f.read(size)
    check(len(raw)==size,'short read')
    return raw
def table(f,bs,n,i):
    h=bytearray(read_at(f,i*bs,bs))
    check(h[:8]==b'EFI PART','signature')
    sz,crc=struct.unpack_from('<II',h,12)
    h[16:20]=bytes(4)
    check(92<=sz<=bs and zlib.crc32(h[:sz])==crc,'header CRC')
    cur,alt,first,last=struct.unpack_from('<QQQQ',h,24)
    pos,count,width,expected=struct.unpack_from('<QIII',h,72)
    check(cur==i and alt==n-i and 1<first<=last<n-1,'bounds')
    check(1<=count<=4096 and width==128,'table shape')
    length=count*width
    check((2<=pos and pos*bs+length<=first*bs) if i==1 else (last<pos and pos*bs+length<=(n-1)*bs),'location')
    raw=read_at(f,pos*bs,length)
    actual=zlib.crc32(raw)
    stable=raw==read_at(f,pos*bs,length)
    print('count',count,'width',width,'table_lba',pos,'stored',hex(expected),'read',hex(actual),'stable',stable,'entries_ok',actual==expected)
    return (bytes(h[40:72]),raw,stable and expected==actual)
def compare(f,bs,n):
    tables=[]
    for name,i in [('primary',1),('backup',n-1)]:
        print(name,end=' ')
        try: t=table(f,bs,n,i)
        except (OSError,ValueError) as e:
            print('STOP',e)
            continue
        tables.append(t)
        if t[2]:
            for j in (13,48):
                e=t[1][128*(j-1):128*j]
                if len(e)==128 and e[56:].decode('utf-16le',errors='replace').split(chr(0))[0]==('boot_a' if j==13 else 'boot_b'):
                    b=e[54]
                    print('entry',j,'active',bool(b&4),'successful',bool(b&64),'unbootable',bool(b&128))
    if len(tables)!=2:return False
    (ah,a,av),(bh,b,bv)=tables
    print('geometry_id_match',ah==bh,'entries_match',a==b)
    if len(a)==len(b) and a!=b:
        delta=[j for j,(x,y) in enumerate(zip(a,b)) if x!=y]
        print('diff_bytes',len(delta),'only_ab_flag_bytes',all(j%128==54 for j in delta),'first_entry_and_byte',[(j//128+1,j%128) for j in delta[:12]])
    return av and bv and ah==bh and a==b
def main():
    check(os.getuid()==0 and b'oneplus,caihong' in Path('/proc/device-tree/compatible').read_bytes().split(bytes(1)),'device or uid')
    check(os.stat('/').st_dev==os.stat('/dev/sda14').st_rdev,'root')
    for name,num in [('boot_a',13),('boot_b',48)]:
        check((Path('/dev/disk/by-partlabel')/name).resolve()==Path('/dev/sde'+str(num)),'mapping')
    d=Path('/sys/class/block/sde')
    bs=int((d/'queue/logical_block_size').read_text())
    check(bs==4096,'block size')
    n=int((d/'size').read_text())*512//bs
    print('=== GPT sde (read only) ===')
    with open('/dev/sde','rb',buffering=0) as f:
        ok=compare(f,bs,n)
    print('=== BT ===')
    p=Path('/usr/lib/firmware/qca/hmtnv20.bin')
    print('NVM verified',p.is_file() and p.stat().st_size==9508 and hashlib.sha256(p.read_bytes()).hexdigest()=='c26b340bbc8b617304610c774627ac4879194705eea7a7c7b13e3593903befd9')
    logs=run('dmesg','--color=never').splitlines()
    print('WCN7850',any('setting up wcn7850' in l for l in logs),'NVM errors',[l for l in logs if 'hmtnv20' in l and 'fail' in l.lower()][:3])
    out=run('bluetoothctl','show')
    print('powered', 'Powered: yes' in out,'placeholder', '00:00:00:00:5A:AD' in out)
    clock()
    print('chrony sources in 198.18/15:',sum('198.18.' in l or '198.19.' in l for l in run('chronyc','-n','sources').splitlines()))
    check(ok,'GPT not verified; no writes')
if __name__=='__main__':
    try: main()
    except (ValueError,OSError) as e:sys.exit('STOP '+str(e))
