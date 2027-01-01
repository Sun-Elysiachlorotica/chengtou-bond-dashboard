from pathlib import Path
import gzip
import json
from datetime import datetime, timezone, timedelta

root = Path(__file__).resolve().parents[1]
site = root / "build/pages"
site.mkdir(parents=True, exist_ok=True)
html = (root / "城投债看板.html").read_text(encoding="utf8")
head, script = html.split('<div class="overlay" id="updOverlay"', 1)
raw, js = script.split("const D = ", 1)[1].split(";\nconst ASOF", 1)
data = json.loads(raw)
if len(data["b"]) < 110000 or not data["asof"]:
    raise ValueError("Incomplete national snapshot")
documents = json.loads((root / "data/disclosures.json").read_text("utf8"))["documents"]
if not documents or any(not d["url"].startswith("https://static.sse.com.cn/disclosure/") for d in documents.values()):
    raise ValueError("Missing or invalid public disclosures")
data["disclosures"] = list(documents.values())
raw = json.dumps(data, ensure_ascii=False, separators=(",",":"))
(site / "snapshot.bin").write_bytes(gzip.compress(raw.encode(), mtime=0))
(site / "echarts.min.js").write_bytes((root / "scripts/echarts.min.js").read_bytes())
head = head.replace("离线快照", "在线版 v6.0").replace("地方国企标准化债务观察", "城投债观察 v6.0")
head = head.replace('onclick="openUpdatePanel()"', 'disabled').replace("一键更新", "复制查询链接")
stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
head = head.replace('<footer class="credit">', f'<footer class="credit">页面生成于 {stamp} 北京时间 · ')
js = "const ASOF" + js.split("/* --- 一键更新", 1)[0]
share = (root / "scripts/share.js").read_text(encoding="utf8")
js = js.replace("fillProv();\nfillCity();\nrenderAll();", share)
if share not in js:
    raise ValueError("Dashboard initialization changed")
(site / "dashboard.js").write_text("function startDashboard(D){\n" + js + "\n}", encoding="utf8")
head += """
<dialog id="loading" open style="position:fixed;top:36%;border:none;border-radius:12px;padding:24px;color:#07554f;box-shadow:0 6px 36px #1233;z-index:100">正在加载全国债券数据…</dialog>
<script src="echarts.min.js"></script>
<script src="dashboard.js"></script>
<script>
(async () => {
  const status = document.querySelector('#loading');
  try {
    const res = await fetch('snapshot.bin');
    if (!res.ok) throw Error(res.status);
    const stream = res.body.pipeThrough(new DecompressionStream('gzip'));
    startDashboard(await new Response(stream).json());
    status.remove();
  } catch (error) {
    console.error(error);
    status.textContent = '加载失败，请刷新重试或换用新版浏览器。';
  }
})();
</script></body></html>
"""
(site / "index.html").write_text(head, encoding="utf8")
print(data["asof"], len(data["b"]))
