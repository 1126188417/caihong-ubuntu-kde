"""Check the staged board kernel without loading any kernel modules."""
import json
import sys
from pathlib import Path


def inspect(root, release):
    base = (root / "lib/modules" / release).resolve()
    base.relative_to(root.resolve())
    lines = (root / "etc/modules-load.d/caihong.conf").read_text().splitlines()
    wanted = {s.partition("#")[0].strip().replace("-", "_") for s in lines} - {""}
    if not wanted:
        raise ValueError("empty caihong module list")
    deps = {}
    index = {}
    for entry in (base / "modules.dep").read_text().splitlines():
        mod, rest = entry.split(":", 1)
        deps[mod] = rest.split()
        name = Path(mod).name.split(".ko")[0].replace("-", "_")
        index.setdefault(name, []).append(mod)
    required = wanted | {"zram", "qcom_q6v5_pas"}
    bad = sorted(n for n in required if len(index.get(n, [])) != 1)
    if bad:
        raise ValueError(f"unresolved or ambiguous modules: {bad}")
    pending = [index[n][0] for n in required]
    seen = set()
    while pending:
        item = pending.pop()
        if item in seen:
            continue
        path = (base / item).resolve(strict=True)
        path.relative_to(base)
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(item)
        seen.add(item)
        pending.extend(deps[item])
    return dict(kernel_release=release, configured=len(wanted), required=sorted(required),
                files_with_dependencies=len(seen), loaded_on_device=False,
                early_initramfs_checked=False)


if __name__ == "__main__":
    print(json.dumps(inspect(Path(sys.argv[1]), sys.argv[2]), indent=2))
