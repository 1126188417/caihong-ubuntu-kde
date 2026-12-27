"""Caihong: check local headers and stage pinned split files only. No root, no install."""
import hashlib, os, time, tempfile, urllib.request, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
REV = "ea7880a94e92cba3b010a43058491cd3c744aa56"
SUB = "qcom/sm8650/Oneplus/caihong/"
URL = "https://raw.githubusercontent.com/Osilvfe/caihong-linux-rootfs/" + REV + "/firmware/" + SUB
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

def prepare(src, dst):
    todo = []
    for name, (size, _) in FILES.items():
        p = src / name
        if p.is_file():
            if p.stat().st_size != size or not matches(name, p.read_bytes()):
                raise ValueError("版本不匹配 " + name)
        elif name.endswith(".mbn"):
            raise ValueError("缺少主文件 " + name)
        elif p.is_symlink() or p.exists() or any(Path(str(p)+s).exists() for s in (".xz",".zst",".gz")):
            raise ValueError("存在其他格式 " + name)
        else:
            todo.append(name)
    print("4 MBN OK | 分段缺少", len(todo), flush=True)
    if not todo:
        print("分段已齐全，未下载")
        return
    dst.mkdir(mode=0o700, exist_ok=True)
    if dst.is_symlink() or dst.stat().st_uid != os.getuid() or dst.stat().st_mode & 0o077:
        raise ValueError("缓存目录权限异常")
    def fetch(name):
        out = dst / name
        if out.is_symlink():
            raise ValueError("缓存路径异常")
        if out.is_file() and out.stat().st_size == FILES[name][0] and matches(name, out.read_bytes()):
            return
        for attempt in range(3):
            try:
                with urllib.request.urlopen(URL+name, timeout=25) as r:
                    data = r.read(FILES[name][0]+1)
                if not matches(name, data):
                    raise ValueError("校验失败 "+name)
                with tempfile.NamedTemporaryFile(dir=dst, delete=False) as f:
                    f.write(data)
                os.replace(f.name, out)
                return
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(2)
    pool = ThreadPoolExecutor(4)
    try:
        for i,_ in enumerate(pool.map(fetch,todo),1):
            if i%10 == 0:
                print(i,"/",len(todo),flush=True)
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    for n in todo:
        if not matches(n,(dst/n).read_bytes()):
            raise ValueError("复核失败 "+n)
    print("DSP READY",len(todo),"已校验，仅保存到 ~/caihong-dsp-ea7880，未安装")
if __name__=="__main__":
    try:
        if os.geteuid()==0:
            sys.exit("不要用 sudo")
        if b"oneplus,caihong" not in Path("/sys/firmware/devicetree/base/compatible").read_bytes().split(b"\0"):
            sys.exit("不是 caihong")
        prepare(Path("/lib/firmware")/SUB,Path.home()/"caihong-dsp-ea7880")
    except (OSError, ValueError) as e:
        sys.exit("STOP "+str(e))
