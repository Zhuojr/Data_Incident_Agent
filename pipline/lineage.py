import json
import config

def load_manifest(path=None):
    path=path or config.MANIFEST_PATH
    with open(path,encoding="utf-8") as handle:
        manifest=json.load(handle)
    return manifest

def models_of(manifest):
    return manifest.get("models",manifest)

def _reverse(manifest):
    """refs 图反转：{模型: [依赖它的模型]}"""
    reverse = dict((name, []) for name in models_of(manifest))#先给每个模型准备一个空的“下游列表”。
    for name, meta in models_of(manifest).items():
        for ref in meta.get("refs", []):
            reverse.setdefault(ref, []).append(name)
    return reverse

def upstream(manifest, model):
    """模型的上游（不含 raw 表），按拓扑顺序返回。"""
    order = manifest.get("order") or []
    seen = set()
    stack = list(models_of(manifest).get(model, {}).get("refs", []))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(models_of(manifest).get(current, {}).get("refs", []))
    ordered = [name for name in order if name in seen]
    return ordered or sorted(seen)

def downstream(manifest, model):
    """模型的下游（影响面），按拓扑顺序返回。"""
    order = manifest.get("order") or []
    reverse = _reverse(manifest)
    seen = set()
    stack = list(reverse.get(model, []))
    while stack:
        current = stack.pop()
        if current in seen or current == model:
            continue
        seen.add(current)
        stack.extend(reverse.get(current, []))
    ordered = [name for name in order if name in seen]
    return ordered or sorted(seen)

def upstream_raws(manifest, model):
    """模型及其全部上游读了哪些 raw 表（排序后返回）。"""
    related = set(models_of(manifest).get(model, {}).get("raws", []))
    for name in upstream(manifest, model):
        related.update(models_of(manifest).get(name, {}).get("raws", []))
    return sorted(related)


def direct_raws(manifest, model):
    return sorted(models_of(manifest).get(model, {}).get("raws", []))


def descendants_and_self(manifest, model):
    """影响面 + 自己，按拓扑顺序（分诊报告里用）。"""
    order = manifest.get("order") or []
    names = set([model]) | set(downstream(manifest, model))
    return [name for name in order if name in names]


def topological_order(manifest):
    return manifest.get("order") or sorted(models_of(manifest))