"""Install verified caihong split files only. No network or device control."""
import hashlib, os, sys, stat, tempfile, shutil
from pathlib import Path
REV = "ea7880a94e92cba3b010a43058491cd3c744aa56"
SUB = "qcom/sm8650/Oneplus/caihong/"
FILES = {
 "adsp.b00": [
  1876,
  "45c9bac99db7172a30fd67a8c74dcb23b01f010d"
 ],
 "adsp.b01": [
  21032,
  "2c9adcdafe55bce636e02e96f69c01b048f30bd9"
 ],
 "adsp.b02": [
  131532,
  "0e656b47557caf467b7b2858087b5b65c6ee92d7"
 ],
 "adsp.b03": [
  88232,
  "c7041d57079341454c6cb2eda8f292d315bd7bd6"
 ],
 "adsp.b04": [
  28084,
  "ef1f6450fefbcbdd2d4a4ba776f0b5d3cea63e15"
 ],
 "adsp.b05": [
  51280,
  "1e1eaf3a3d0e48469bd952573c07e0a4adaad288"
 ],
 "adsp.b06": [
  733184,
  "27abbb63f9dc58f0021cec1506a7afa15dfe5f8e"
 ],
 "adsp.b07": [
  240,
  "da6c9afc0e068b651b4657aec347629cf7aff17f"
 ],
 "adsp.b08": [
  9732,
  "f97af6d5ad864d7fcc04d15285e914c9215e3189"
 ],
 "adsp.b09": [
  2810884,
  "b7035c9fe1d817121ddae870fd36c58203f25c39"
 ],
 "adsp.b10": [
  370332,
  "8ab14b20c2a14eb730df8dc108c829a501b122bc"
 ],
 "adsp.b11": [
  2584,
  "aa08166d881366a31daad33411cd51d552ac7e7b"
 ],
 "adsp.b12": [
  11872,
  "cd1156651ab7f7c1642776dd3703f376bfc8fc93"
 ],
 "adsp.b13": [
  1212,
  "697d646a17b92c39bba02dccb2643715f90c8e66"
 ],
 "adsp.b14": [
  239752,
  "f290ff20f0015cec7c9ec9581eef9a7c49e8e832"
 ],
 "adsp.b15": [
  154732,
  "eae3416176ca1f828cafe1eb65fd42c82b50f59a"
 ],
 "adsp.b16": [
  1032192,
  "4e0bc24d0226c94554972617999fc4c511e4f8af"
 ],
 "adsp.b17": [
  3060868,
  "09ceaff4716e708e93643a92c89da15706ecdcb1"
 ],
 "adsp.b18": [
  42784,
  "28d0466804a4304ad5cf2bbb050189e690e2a3c0"
 ],
 "adsp.b19": [
  272,
  "fe872f332606124a257b39e64b1fb2b06acf1690"
 ],
 "adsp.b20": [
  450500,
  "f33ae49c790a7e77aee86d7fec5772a48e1848d1"
 ],
 "adsp.b21": [
  610304,
  "2bce815ae134b16c4c60c6b62ac066843ae59954"
 ],
 "adsp.b22": [
  3016536,
  "b45d8ca04a33466fd21431319f0cc409e81ba330"
 ],
 "adsp.b23": [
  7380996,
  "a2e9e29b9a5633ad3aca32399714ae9b2a4dc348"
 ],
 "adsp.b25": [
  108,
  "1f64eeaf89e38e822189cf23e4616be0164d3767"
 ],
 "adsp.b26": [
  12492,
  "fd5eb1ab530be2e7d8b703aba6ff4c98bf4fe738"
 ],
 "adsp.b27": [
  39304,
  "b60ff643dfed7d4b9395a0c60a552afc08fbd2ab"
 ],
 "adsp.b28": [
  777636,
  "ce01a1e926c2731c0418c0e0feb8071a2aa52cf2"
 ],
 "adsp.b29": [
  199792,
  "adeaca33bc6aa8bef834debc75ec9c4d63b98641"
 ],
 "adsp.b30": [
  169348,
  "4b3f4670dfa3cb09f35e11622097acf81e180037"
 ],
 "adsp.b31": [
  8412,
  "3de493c13fa4217957b65d272e18f3a735674950"
 ],
 "adsp.b32": [
  104753,
  "0ea4804d9b60eb7382f411c8f4f513e526424645"
 ],
 "adsp.b33": [
  17652,
  "3afb05b9ef62c3a9b3656bda6d731a0f0ead215e"
 ],
 "adsp.b34": [
  173984,
  "8b70f509f745f60e8e99a23cfc9dedf95ca3d6a9"
 ],
 "adsp.b35": [
  90424,
  "1bc8ccce862339a86fe663fea4f344d13511b547"
 ],
 "adsp.b36": [
  68048,
  "f5411e1cbf311d538cc42f7f98772f2ac9132007"
 ],
 "adsp.b37": [
  8648,
  "e6009074b2dd69e076be117e3da1bdf89c2db6a4"
 ],
 "adsp.b38": [
  54092,
  "3c5bee20eb38453c1c56a71e83f3f2fc64f69068"
 ],
 "adsp.b39": [
  82,
  "a9030c585f8201931591a951a6b6f1fe367d1280"
 ],
 "adsp.b40": [
  393216,
  "4f73b103b00342ab6b2ddd103c12d4bb80158dd4"
 ],
 "adsp.b41": [
  11608612,
  "709a031003d221b059207c089dc5be21c14d1b14"
 ],
 "adsp.b42": [
  1118216,
  "96272f21f43fb2f117ee15e4ab0744730d86aa06"
 ],
 "adsp.b43": [
  20,
  "265d518302f0148f127f125e24b3f49715875e82"
 ],
 "adsp.b44": [
  77944,
  "f0a10f93216c782c474222aef79c895866aa0e7e"
 ],
 "adsp.b45": [
  28172,
  "8c46cbddd19ba3dbe58d3c3ba09720f95d547ee7"
 ],
 "adsp.b46": [
  32264,
  "9fa3951b5ac5e9c639faab75bf8bccbfd21f91d3"
 ],
 "adsp.b47": [
  501612,
  "4e01347dcb0675d1cd10079295eaad4cd1d8205c"
 ],
 "adsp.b48": [
  10948,
  "9657f10a97fa9e259d72e2f9aac7e621c2f268cf"
 ],
 "adsp.b49": [
  375016,
  "6533a69ea770de59460e91fe6f548cc56436dd82"
 ],
 "adsp.b50": [
  933888,
  "af91e7a6276ad57b209afe18f104d1a1b248d943"
 ],
 "adsp.b51": [
  83815,
  "3a031807cf8c6b0e81845200844d70c71670e62f"
 ],
 "adsp.b52": [
  962560,
  "46629b1e0376d7f885410bd079e44ff9135cdc0f"
 ],
 "adsp.b53": [
  53248,
  "e650c840ddd79f05f0fc2cc518397d6aff9f7d8c"
 ],
 "adsp.b54": [
  5106496,
  "8203c414ff7cd2b270aec356d0d6ded99043cff2"
 ],
 "adsp.b56": [
  6488,
  "fe52729f61752eac41f97913048e2097f27e2666"
 ],
 "adsp.mbn": [
  8364,
  "bc6665fd10e3315aaa93ff5789613568ef6553a0"
 ],
 "adsp_dtb.b00": [
  148,
  "0a9eaa3a72cacc213170b02a32efc5248a6debc5"
 ],
 "adsp_dtb.b01": [
  56884,
  "10485a0d2596e09236c0806f2159391cc6bdd497"
 ],
 "adsp_dtb.b02": [
  3896,
  "b903e697616099af2e2d47d15b62e67b756bdd63"
 ],
 "adsp_dtb.mbn": [
  4044,
  "674ee35d4e379ba602a3262011870b1730a946dc"
 ],
 "cdsp.b00": [
  564,
  "b1813e26975e8a4d894d25d485e22e01842160f4"
 ],
 "cdsp.b01": [
  26508,
  "e32f0f828feb1a43adefcd861aa4161ea48c286b"
 ],
 "cdsp.b02": [
  84452,
  "5ead4d91b28f3c111a8a740a1fda76cd377415c9"
 ],
 "cdsp.b03": [
  122610,
  "97b3ad84d90c25a88b8de5193a7f8ca6bdd5d7f3"
 ],
 "cdsp.b04": [
  1192,
  "a52f9743b1b49a2941bfd8dffad7c49f5a316ec6"
 ],
 "cdsp.b05": [
  2217220,
  "ebcbe4c285192c8c12521d903dbf7f2f2ce72162"
 ],
 "cdsp.b06": [
  114696,
  "486c11772e0f99fcf79b5f3031301e08ae70d587"
 ],
 "cdsp.b07": [
  2776,
  "44471e836821a41f430f24b35bf511a4a9507bd0"
 ],
 "cdsp.b08": [
  116918,
  "a0e9ec3d9b014b581770c243850b0413df107305"
 ],
 "cdsp.b09": [
  3043668,
  "80b99754b4371806135627c2a32ed13f6ff713f7"
 ],
 "cdsp.b10": [
  65224,
  "d8a6cfbb4f0de3a10f1338d0f3853c45ac47816a"
 ],
 "cdsp.b11": [
  4272,
  "69b6dff5748078c22eadc0ad6018c8d6ae3b15bc"
 ],
 "cdsp.b12": [
  104240,
  "58954f3e319a768e21300274473e1566c0570e0d"
 ],
 "cdsp.b13": [
  4704,
  "9d379dc0936f0bbd7842ec76fbec32a4ef084875"
 ],
 "cdsp.b15": [
  4520,
  "18da1697a195327fd0c5dff837858321cd5f3787"
 ],
 "cdsp.mbn": [
  5084,
  "7313c6e120ed807331d2d7b4e6642ea35a3b0438"
 ],
 "cdsp_dtb.b00": [
  148,
  "7089f7e90b1dff8dcb6859931fd6e2d0cde4d128"
 ],
 "cdsp_dtb.b01": [
  31200,
  "b776ed9d879d6233daaf7488513b2d10094f7dcf"
 ],
 "cdsp_dtb.b02": [
  3896,
  "86a47fa24aa2678d34d87ea29de9bad8825b2a3d"
 ],
 "cdsp_dtb.mbn": [
  4044,
  "f92d83fdaa3234d29e9e9783a242ac2374909f5e"
 ]
}
def matches(name, data):
    length, oid = FILES[name]
    return len(data) == length and hashlib.sha1(f"blob {length}\0".encode()+data).hexdigest() == oid

SEGS = sorted(n for n in FILES if not n.endswith(".mbn"))
MARK = ".caihong-split-" + REV
def require(test, message):
    if not test:
        raise ValueError(message)

def read(folder, name):
    p = folder / name
    meta = p.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_size == FILES[name][0], "异常文件 " + name)
    with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        data = f.read(meta.st_size + 1)
    require(matches(name, data), "校验失败 " + name)
    return data

def run(dst, src, action):
    mark = dst / MARK
    require(len(SEGS)==76 and len(FILES)==80, "清单异常")
    if action == "undo":
        require(not mark.is_symlink() and mark.is_file() and mark.read_text()==REV, "没有本工具的安装记录")
        present = [n for n in SEGS if os.path.lexists(dst/n)]
        for n in present:
            read(dst, n)
        for n in present:
            (dst/n).unlink()
        mark.unlink()
        os.sync()
        print("DSP REMOVED", len(present))
        return
    require(action=="install", "参数错误")
    for n in FILES:
        if n not in SEGS:
            read(dst,n)
    if mark.exists() and not mark.is_symlink() and mark.read_text()==REV:
        for n in SEGS:
            read(dst,n)
        print("DSP INSTALLED 76 (already verified)")
        return
    require(not os.path.lexists(mark), "安装记录冲突")
    for n in SEGS:
        for suffix in ("",".gz",".xz",".zst"):
            require(not os.path.lexists(dst/(n+suffix)), "已有分段，停止 " + n)
    require(shutil.disk_usage(dst).free > 128*1024**2, "空间不足")
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=dst) as tmp:
        stage = Path(tmp)
        for n in SEGS:
            p = stage/n
            p.write_bytes(read(src,n))
            p.chmod(0o644)
            read(stage,n)
        created=[]
        try:
            with mark.open("x") as f:
                created.append(mark)
                f.write(REV)
                f.flush()
                os.fsync(f.fileno())
            for n in SEGS:
                os.link(stage/n,dst/n)
                created.append(dst/n)
            for n in FILES:
                read(dst,n)
            os.sync()
        except BaseException:
            for p in reversed(created):
                p.unlink(missing_ok=True)
            raise
    print("DSP INSTALLED 76 | 80/80 verified | 未重启")

if __name__=="__main__":
    try:
        require(os.geteuid()==0,"需要管理员权限")
        require(b"oneplus,caihong" in Path("/sys/firmware/devicetree/base/compatible").read_bytes().split(b"\0"),"机型不匹配")
        base=Path("/usr/lib/firmware")/SUB
        require(base.resolve(strict=True)==base and base.is_dir(),"固件路径异常")
        for p in [base,*base.parents]:
            info=p.stat()
            require(info.st_uid==0 and not info.st_mode&0o022,"不安全的目标目录 "+str(p))
        action=sys.argv[1]
        src=Path(sys.argv[2]) if action=="install" else None
        if src:
            require(src.is_absolute() and src.resolve(strict=True)==src and src.is_dir() and src.stat().st_uid==int(os.environ['SUDO_UID']),"下载目录异常")
        run(base,src,action)
    except (OSError,ValueError,KeyError,IndexError) as exc:
        sys.exit("STOP "+str(exc))
