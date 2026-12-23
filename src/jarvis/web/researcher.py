"""High-level agentic web research, multi-hop dossiers, and Time Machine diffs powered by Keenable."""

from __future__ import annotations

import asyncio
import datetime
import html
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from jarvis.config import PROJECT_ROOT
from jarvis.core.cancellation import CancellationToken
from jarvis.web.keenable_client import KeenableClient, KeenableFetchResponse, KeenableSearchResponse


@dataclass
class SourceItem:
    title: str
    url: str
    snippet: str = ""
    published_at: str | None = None
    fetched: bool = False
    status: str = "ok"

    def to_dict(self) -> dict[str, object]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "published_at": self.published_at,
            "fetched": self.fetched,
            "status": self.status,
        }


@dataclass
class ResearchReport:
    query: str
    mode: str
    sources: list[SourceItem] = field(default_factory=list)
    extracted_context: str = ""
    total_credits: float = 0.0
    latency_ms: float = 0.0
    used_public_fallback: bool = False
    dossier_md_path: str | None = None
    dossier_html_path: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "mode": self.mode,
            "sources": [s.to_dict() for s in self.sources],
            "total_credits": round(self.total_credits, 4),
            "latency_ms": round(self.latency_ms, 1),
            "used_public_fallback": self.used_public_fallback,
            "dossier_md_path": self.dossier_md_path,
            "dossier_html_path": self.dossier_html_path,
        }


def _slugify(text: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", text.strip())
    return s.strip("_")[:48] or "dossier"


def _save_dossier_files(report: ResearchReport, output_dir: Path | None = None) -> tuple[Path, Path]:
    target_dir = output_dir or (PROJECT_ROOT / "data" / "dossiers")
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    stem = f"{ts}_{_slugify(report.query)}"
    md_path = target_dir / f"{stem}.md"
    html_path = target_dir / f"{stem}.html"

    md_lines = [
        f"# STARK 情报档案：{report.query}",
        "",
        f"> 生成时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | 模式：`{report.mode}` | 耗时：{report.latency_ms:.0f} ms | 来源数：{len(report.sources)}",
        "",
        "## 来源清单",
        "",
    ]
    for idx, s in enumerate(report.sources, 1):
        flag = "已精读" if s.fetched else "摘要"
        md_lines.append(f"{idx}. **[{s.title}]({s.url})** (`{flag}`)")
    md_lines.extend(["", "## 采集详情", "", report.extracted_context, ""])
    md_text = "\n".join(md_lines)
    md_path.write_text(md_text, encoding="utf-8")

    items_html = "\n".join(
        f"<li><span class='badge'>{'已精读' if s.fetched else '摘要'}</span> "
        f"<a href='{html.escape(s.url)}' target='_blank'>{html.escape(s.title)}</a>"
        f"<p>{html.escape(s.snippet)}</p></li>"
        for s in report.sources
    )
    html_doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>STARK Dossier — {html.escape(report.query)}</title>
<style>
body{{background:#060a10;color:#e6f4ff;font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;max-width:960px;margin:32px auto;padding:0 24px;line-height:1.6}}
h1{{color:#f5b041;border-bottom:1px solid rgba(245,176,65,.35);padding-bottom:10px}}
.meta{{color:#7dd3fc;font-family:Consolas,monospace;font-size:13px;margin-bottom:20px}}
.badge{{background:rgba(0,229,255,.15);color:#00e5ff;border:1px solid rgba(0,229,255,.4);padding:2px 8px;border-radius:6px;font-size:12px;margin-right:6px}}
a{{color:#38bdf8;text-decoration:none}} a:hover{{text-decoration:underline}}
pre{{background:#0b1524;border:1px solid rgba(0,229,255,.25);padding:16px;border-radius:8px;white-space:pre-wrap;color:#cde8ff}}
li{{margin-bottom:14px}} p{{color:#93adc7;margin:4px 0}}
</style></head><body>
<h1>◈ STARK 情报档案：{html.escape(report.query)}</h1>
<div class="meta">MODE: {html.escape(report.mode)} | SOURCES: {len(report.sources)} | LATENCY: {report.latency_ms:.0f} ms</div>
<h2>核心来源</h2><ul>{items_html}</ul>
<h2>深度提取正文</h2><pre>{html.escape(report.extracted_context)}</pre>
</body></html>"""
    html_path.write_text(html_doc, encoding="utf-8")
    return md_path, html_path


class KeenableResearcher:
    """Orchestrates fast search, batch page reading, multi-hop dossiers, and Time Machine diffs."""

    def __init__(self, client: KeenableClient) -> None:
        self.client = client

    async def quick_search(
        self,
        query: str,
        *,
        mode: str = "realtime",
        max_results: int = 6,
        site: str | None = None,
        published_after: str | None = None,
        token: CancellationToken | None = None,
    ) -> KeenableSearchResponse:
        chosen_mode = "pro" if mode == "pro" else "realtime"
        return await self.client.search(
            query,
            mode=chosen_mode,
            max_results=max_results,
            site=site,
            published_after=published_after,
            token=token,
        )

    async def read_pages(
        self,
        urls: list[str],
        *,
        question: str | None = None,
        live: bool = False,
        max_chars: int | None = None,
        token: CancellationToken | None = None,
    ) -> KeenableFetchResponse:
        prompt = None
        if question:
            prompt = f"围绕以下问题精准提取关键事实、数据与结论，使用简洁 Markdown：{question.strip()}"
        return await self.client.fetch(
            urls,
            max_chars=max_chars,
            prompt=prompt,
            max_age_hours=0 if live else None,
            token=token,
        )

    async def deep_research(
        self,
        query: str,
        *,
        top_k: int = 3,
        published_after: str | None = None,
        site: str | None = None,
        live: bool = False,
        token: CancellationToken | None = None,
    ) -> ResearchReport:
        t0 = time.monotonic()
        search_resp = await self.client.search(
            query,
            mode="pro",
            max_results=max(top_k + 3, 6),
            site=site,
            published_after=published_after,
            token=token,
        )
        return await self._assemble_from_results(
            query=query,
            mode="deep_research",
            results=list(search_resp.results),
            top_k=top_k,
            live=live,
            t0=t0,
            initial_credits=float(search_resp.usage.credits) if search_resp.usage else 0.0,
            used_public=search_resp.used_public_fallback,
            save_dossier=False,
            output_dir=None,
            token=token,
        )

    async def multi_hop_research(
        self,
        query: str,
        *,
        sub_queries: list[str] | None = None,
        top_k: int = 4,
        published_after: str | None = None,
        save_dossier: bool = True,
        output_dir: Path | None = None,
        token: CancellationToken | None = None,
    ) -> ResearchReport:
        """Parallel multi-angle Pro search + domain-diverse batch fetch + optional dossier export."""
        t0 = time.monotonic()
        angles = sub_queries or [
            query,
            f"{query} latest developments benchmark 2026",
            f"{query} technical architecture comparison",
        ]
        search_tasks = [
            self.client.search(
                ang,
                mode="pro",
                max_results=4,
                published_after=published_after,
                token=token,
            )
            for ang in angles[:3]
        ]
        responses = await asyncio.gather(*search_tasks, return_exceptions=True)

        merged_results = []
        seen_urls: set[str] = set()
        total_credits = 0.0
        used_public = False
        for resp in responses:
            if isinstance(resp, Exception):
                continue
            used_public = used_public or resp.used_public_fallback
            if resp.usage:
                total_credits += float(resp.usage.credits or 0.0)
            for r in resp.results:
                if r.url not in seen_urls:
                    seen_urls.add(r.url)
                    merged_results.append(r)

        return await self._assemble_from_results(
            query=query,
            mode="multi_hop_dossier",
            results=merged_results,
            top_k=top_k,
            live=False,
            t0=t0,
            initial_credits=total_credits,
            used_public=used_public,
            save_dossier=save_dossier,
            output_dir=output_dir,
            token=token,
        )

    async def _assemble_from_results(
        self,
        *,
        query: str,
        mode: str,
        results: list[object],
        top_k: int,
        live: bool,
        t0: float,
        initial_credits: float,
        used_public: bool,
        save_dossier: bool,
        output_dir: Path | None,
        token: CancellationToken | None,
    ) -> ResearchReport:
        total_credits = initial_credits
        selected_urls: list[str] = []
        seen_domains: set[str] = set()
        leftover: list[str] = []
        for item in results:
            url = getattr(item, "url", "")
            domain = urlparse(url).netloc.lower()
            if domain and domain not in seen_domains:
                seen_domains.add(domain)
                selected_urls.append(url)
            else:
                leftover.append(url)
            if len(selected_urls) >= top_k:
                break
        for url in leftover:
            if len(selected_urls) >= top_k:
                break
            selected_urls.append(url)

        fetched_map: dict[str, str] = {}
        fetched_status: dict[str, str] = {}
        if selected_urls:
            prompt = f"请从本网页中提取与「{query}」最相关的核心事实、关键数据、日期和结论，忽略导航栏与广告。"
            try:
                fetch_resp = await self.client.fetch(
                    selected_urls,
                    max_chars=4500,
                    prompt=prompt if self.client.is_authenticated else None,
                    max_age_hours=0 if live else None,
                    token=token,
                )
                for page in fetch_resp.results:
                    fetched_status[page.url] = page.status
                    if page.status == "ok" and page.content.strip():
                        fetched_map[page.url] = page.content.strip()[:4500]
                    if page.usage:
                        total_credits += float(page.usage.credits or 0.0)
            except Exception:
                pass

        sources: list[SourceItem] = []
        context_sections: list[str] = []
        for idx, res in enumerate(results, start=1):
            url = str(getattr(res, "url", ""))
            title = str(getattr(res, "title", "") or url)
            snippet = str(res.best_snippet) if hasattr(res, "best_snippet") else ""
            pub = getattr(res, "published_at", None)
            body = fetched_map.get(url, "")
            sources.append(
                SourceItem(
                    title=title,
                    url=url,
                    snippet=snippet[:320],
                    published_at=pub,
                    fetched=bool(body),
                    status=fetched_status.get(url, "snippet"),
                )
            )
            section = f"[{idx}] {title}\nURL: {url}"
            if pub:
                section += f"\nPublished: {pub}"
            if body:
                section += f"\nExtracted Content:\n{body}"
            elif snippet:
                section += f"\nSnippet: {snippet}"
            context_sections.append(section)

        report = ResearchReport(
            query=query,
            mode=mode,
            sources=sources,
            extracted_context="\n\n---\n\n".join(context_sections),
            total_credits=total_credits,
            latency_ms=(time.monotonic() - t0) * 1000.0,
            used_public_fallback=used_public,
        )
        if save_dossier and sources:
            md_p, html_p = _save_dossier_files(report, output_dir=output_dir)
            report.dossier_md_path = str(md_p)
            report.dossier_html_path = str(html_p)
        return report

    async def compare_across_time(
        self,
        target: str,
        date_a: str,
        date_b: str,
        *,
        token: CancellationToken | None = None,
    ) -> dict[str, object]:
        """Compare a URL or topic across two historical dates using Time Machine."""
        is_url = target.strip().startswith(("http://", "https://"))
        if is_url:
            ra, rb = await asyncio.gather(
                self.client.time_machine_fetch([target], as_of=date_a, max_chars=4000, token=token),
                self.client.time_machine_fetch([target], as_of=date_b, max_chars=4000, token=token),
            )
            pa = ra.results[0].content if ra.results and ra.results[0].status == "ok" else "(该时间点无快照)"
            pb = rb.results[0].content if rb.results and rb.results[0].status == "ok" else "(该时间点无快照)"
            return {"target": target, "is_url": True, "date_a": date_a, "content_a": pa, "date_b": date_b, "content_b": pb}

        sa, sb = await asyncio.gather(
            self.client.time_machine_search(target, as_of=date_a, max_results=4, token=token),
            self.client.time_machine_search(target, as_of=date_b, max_results=4, token=token),
        )
        return {
            "target": target,
            "is_url": False,
            "date_a": date_a,
            "results_a": [r.model_dump() for r in sa.results],
            "date_b": date_b,
            "results_b": [r.model_dump() for r in sb.results],
        }
