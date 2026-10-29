"""Build a compact local index from the selected source and delivery manifests."""
from pathlib import Path
import html
import json

ROOT = Path(__file__).resolve().parents[1] / 'data/cad_input'


def main():
    dataset = json.loads((ROOT/'dataset.json').read_text(encoding='utf8'))
    rows = []
    for sample in dataset['records']:
        folder = ROOT/'deliveries'/sample['id']
        links = [f'<a href="{html.escape(sample["path"], quote=True)}">原始 DWG</a>']
        for label, path in [('业务 QGIS','FiberWeave.qgz'),('原图 QGIS','SourceCAD.qgz'),
                            ('证据与交付','workflow.html'),('交互审阅','audit/review-workspace.html')]:
            if (folder/path).exists():
                links.append(f'<a href="deliveries/{sample["id"]}/{path}">{label}</a>')
        preview = f'<img alt="{sample["id"]} 实际业务结果" src="deliveries/{sample["id"]}/qgis-preview.png">' if (folder/'qgis-preview.png').exists() else ''
        rows.append(f'<article><h2>{html.escape(sample["id"])}</h2><p>{html.escape(sample["path"])}</p>{preview}<nav>{" ".join(links)}</nav><small>SHA256 {sample["sha256"]}</small></article>')
    (ROOT/'index.html').write_text('''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>FiberWeave · 五图工程样例</title><style>body{font:16px/1.6 system-ui;background:#f5f6f5;color:#203136;margin:32px auto;max-width:1100px;padding:0 20px}h1{font-size:28px}h2{font-size:20px}article{background:white;padding:20px;margin:18px 0;border:1px solid #cbd3cf}img{display:block;max-width:100%;max-height:420px;object-fit:contain}nav{display:flex;gap:20px;flex-wrap:wrap;margin:16px 0}a{color:#186d78}small{overflow-wrap:anywhere}p{overflow-wrap:anywhere}</style><h1>FiberWeave 1.4.0 · 五图工程样例</h1><p>摩洛哥 1 张，印尼 4 张。原件、八层业务、来源证据与交付流程集中审阅。</p>''' + ''.join(rows)+'</html>', encoding='utf8')


if __name__ == '__main__':
    main()
