"""Single-layout caihong recovery. Default is read-only. Never flashes boot images."""
import hashlib, os, sys, stat, struct, zlib, fcntl
from pathlib import Path

S=4096
N=1013760
F=47*128+54
D='/dev/sde'
def require(ok,reason):
    if not ok: raise ValueError(reason)
def sha(x):return hashlib.sha256(x).hexdigest()
def u(x,p):return struct.unpack_from('<I',x,p)[0]
def crc(h):return zlib.crc32(h[:16]+bytes(4)+h[20:92])
def validate(h,t,backup,expected):
    i,j,lba=(N-1,1,N-5) if backup else (1,N-1,2)
    require(len(h)==S and h[:8]==b'EFI PART' and u(h,12)==92 and u(h,16)==crc(h),'header')
    require(struct.unpack_from('<4Q',h,24)==(i,j,6,N-6),'geometry')
    require(struct.unpack_from('<QII',h,72)==(lba,96,128) and len(t)==3*S,'layout')
    require((u(h,88),zlib.crc32(t))==expected,'table CRC state')
def plan(a,b,pin):
    require(len(a)==6*S and len(b)==5*S and sha(a+b)==pin,'snapshot mismatch')
    h,k=a[S:2*S],b[-S:]
    t,v=a[2*S:5*S],b[:3*S]
    validate(h,t,False,(0x5dd9afb9,)*2)
    validate(k,v,True,(0xff57be1b,0x0d48039e))
    require(h[56:72]==k[56:72] and t[F]==0x37 and v[F]==0x3f and t[:F]+t[F+1:]==v[:F]+v[F+1:],'unexpected difference')
    for n,name,start,flag in [(13,'boot_a',121734,0xf2),(48,'boot_b',533991,0x37)]:
        e=t[(n-1)*128:n*128]
        require(e[56:].decode('utf-16le').rstrip(chr(0))==name and e[54]==flag and struct.unpack_from('<QQ',e,32)==(start,start+49151),'boot layout')
    target=t[:F]+bytes([0x77])+t[F+1:]
    def header(old,secondary):
        new=bytearray(old)
        struct.pack_into('<I',new,88,zlib.crc32(target))
        struct.pack_into('<I',new,16,crc(new))
        validate(new,target,secondary,(0xb4c7c442,)*2)
        return bytes(new)
    return a[:S]+header(h,False)+target+a[5*S:],target+b[3*S:4*S]+header(k,True)
def snapshot(fd):
    return os.pread(fd,6*S,0),os.pread(fd,5*S,(N-5)*S)
def update(fd,old,new):
    # Every intermediate state must match exactly. Complete backup first.
    state=list(old)
    require(snapshot(fd)==old,'changed before write')
    for j,base,blocks in [(1,N-5,(1,4)),(0,0,(3,1))]:
        for block in blocks:
            p=block*S
            out=new[j][p:p+S]
            require(len(out)==S and snapshot(fd)==tuple(state),'changed mid-update')
            print('writing LBA',base+block,flush=True)
            require(os.pwrite(fd,out,(base+block)*S)==S,'short write')
            os.fsync(fd)
            state[j]=state[j][:p]+out+state[j][p+S:]
            require(snapshot(fd)==tuple(state),'readback failed')
        require(state[j]==new[j],'copy mismatch')
        print('verified', 'backup' if j else 'primary',flush=True)
    require(snapshot(fd)==new,'final mismatch')
def board():
    require(os.geteuid()==0 and b'oneplus,caihong' in Path('/proc/device-tree/compatible').read_bytes().split(bytes(1)),'device')
    require(os.stat('/').st_dev==os.stat('/dev/sda14').st_rdev,'root')
    x=Path('/sys/class/block/sde')
    require((x/'queue/logical_block_size').read_text().strip()=='4096' and int((x/'size').read_text())==N*8,'disk')
    require(int(Path('/sys/class/power_supply/qcom-battmgr-bat/capacity').read_text())>=50,'charge')
    rel=os.uname().release
    require(rel=='7.3.0-caihong-candidate-ge767a87a0e2b','kernel changed')
    for letter,n in [('a',13),('b',48)]:
        p=Path('/dev/disk/by-partlabel/boot_'+letter)
        require(p.resolve()==Path(D+str(n)),'mapping')
        with p.open('rb') as f:
            raw=f.read(49152*S)
        require(len(raw)==49152*S and raw[:8]==b'ANDROID!' and (rel.encode() in raw[:64*1024*1024])==(letter=='b'),'kernel match')
        if letter=='b':print('current boot_b SHA256',sha(raw))
def main():
    apply=sys.argv[1:]==['--apply']
    require(apply or not sys.argv[1:],'arguments')
    pin=os.environ.get('GPT_PIN','')
    board()
    old=tuple(Path(name+'.bin').read_bytes() for name in ['primary','backup'])
    require(all(len(x)==1048576 for x in old),'backup sizes')
    old=(old[0][:6*S],old[1][-5*S:])
    new=plan(*old,pin)
    fd=os.open(D,os.O_RDONLY|os.O_NOFOLLOW)
    require(stat.S_ISBLK(os.fstat(fd).st_mode) and snapshot(fd)==old,'live GPT differs')
    os.close(fd)
    print('MATCH | boot_b 37/3f -> 77/77 | 4 blocks | no writes yet')
    if not apply:return
    require(sys.stdin.isatty() and input('Risk of boot failure on interruption. Type MARK-B-77 to write both GPT copies: ')=='MARK-B-77','cancelled')
    board()
    fd=os.open(D,os.O_RDWR|os.O_EXCL|os.O_NOFOLLOW|os.O_SYNC)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        update(fd,old,new)
    finally:os.close(fd)
    fd=os.open(D,os.O_RDONLY|os.O_NOFOLLOW)
    require(snapshot(fd)==new,'reopen verification')
    os.close(fd)
    print('VERIFIED BOTH | no reboot performed')
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,EOFError,KeyboardInterrupt) as e:sys.exit('STOP - do not reboot or retry: '+str(e))
