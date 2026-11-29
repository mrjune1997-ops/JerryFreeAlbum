"""验证 App 的 routeExists 判定逻辑（POST 探测）在真实服务端上的正确性。

为什么保留这个脚本
------------------
这里锁住的是一个**曾经写错、并在真实数据上误导过判断**的细节：

    GET  /api/mobile/albums/1/pack  -> 404    ← 画册 1 不存在（数据缺失）
    POST /api/mobile/albums/1/pack  -> 405    ← 路由在，只是方法不对
    POST /api/mobile/albums/1/xxx   -> 404    ← 路由真的没有

如果按 GET 的 404 判定「路由缺失」，用户一旦重置过画册库、或画册 id 不是 1，
就会看到「电脑端版本较旧」的假警告。这个脚本把三种响应固定下来，
避免以后有人把探测改回 GET。

用法：
    python desktop\\tools\\e2e\\verify_caps.py
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

EXE = os.environ.get(
    "JFA_EXE", r"G:\画册\windows\dist\JerryFreeAlbum\JerryFreeAlbum.exe")
DATA = os.environ.get("JFA_E2E_DATA", r"G:\画册\windows\build\_e2e_v15")
EMPTY = r"G:\画册\windows\build\_e2e_empty"


def req(method, path, body=None, token=None, base=None):
    url = base + path
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=25) as resp:
            payload = resp.read()
            return resp.status, (json.loads(payload.decode("utf-8")) if payload else None)
    except urllib.error.HTTPError as e:
        e.read()
        return e.code, None


def run_case(label, data_dir, port):
    env = dict(os.environ)
    env["FREE_ALBUM_PORT"] = str(port)
    env["FREE_ALBUM_DATA"] = data_dir
    proc = subprocess.Popen([EXE], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:%d" % port
    bad = 0
    print("\n" + "=" * 66)
    print(label)
    print("  data_dir =", data_dir)
    try:
        h = None
        for _ in range(120):
            time.sleep(0.5)
            try:
                c, h = req("GET", "/api/health", base=base)
                if c == 200 and h and h.get("ok"):
                    break
            except Exception:
                pass
        if not h:
            print("  !! 启动失败")
            return 1
        c, al = req("GET", "/api/albums", base=base)
        print("  画册数 =", len(al["albums"]) if al else 0)

        c, st = req("POST", "/api/desktop/sync/start", base=base)
        sb = "http://127.0.0.1:%d" % st["port"]
        c, pair = req("POST", "/api/mobile/pair",
                      {"token": st["pair_token"], "device_id": "caps-" + str(port),
                       "device_name": "caps"}, base=sb)
        tok = pair["device_token"]

        print("  与 App 完全一致的两条探测路径（id 固定 1）：")
        for p in ["/api/mobile/albums/1/pack", "/api/mobile/albums/1/selections"]:
            cg, _ = req("GET", p, token=tok, base=sb)
            cp, _ = req("POST", p, body={}, token=tok, base=sb)
            new = "存在" if cp != 404 else "缺失"
            old = "存在" if cg != 404 else "缺失"
            mark = ""
            if old != new:
                mark = "   <-- 旧的 GET 方案在此误判"
            if new != "存在":
                bad += 1
                mark += "   [FAIL: 新方案也判缺失]"
            print("    %-40s GET=%-3s POST=%-3s | 旧判=%-2s 新判=%-2s%s" % (
                p, cg, cp, old, new, mark))

        print("  对照（真不存在的路径，应判缺失）：")
        p = "/api/mobile/albums/1/nonexistent_route"
        cp, _ = req("POST", p, body={}, token=tok, base=sb)
        ok = cp == 404
        if not ok:
            bad += 1
        print("    %-40s POST=%-3s | 新判=%s %s" % (
            p, cp, "缺失" if ok else "存在", "" if ok else "[FAIL]"))

        req("POST", "/api/desktop/sync/stop", base=base)
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
    return bad


if not os.path.isdir(EMPTY):
    os.makedirs(EMPTY)

fails = 0
fails += run_case("A. 有画册", DATA, 8771)
fails += run_case("B. 空库（旧 GET 方案最容易在这里误判）", EMPTY, 8772)

print("\n" + "=" * 66)
if fails:
    print("FAILED: %d 项" % fails)
    sys.exit(1)
print("全部通过")
