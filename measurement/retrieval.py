"""Deterministic bilingual (EN + TR) and code-identifier retrieval benchmark for core/scripts/search.py.

Builds an isolated temporary vault outside the product checkout (auto-cleaned on exit), indexes a curated
22-note corpus covering English architecture notes, Turkish diacritics and agglutinative stems, camelCase /
snake_case / SA-n code identifiers, boolean NOT/-term exclusions, superseded chains, and validity: rejected
trap notes, then evaluates 24 queries against MRR@5, Recall@8, and 0.0 rejected-note leak thresholds.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRODUCT = HERE.parent
SCRIPTS = PRODUCT / "core/scripts"
for _p in (str(PRODUCT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.scripts._common import configure_utf8_stdio  # noqa: E402
from core.scripts.search import VaultSearchIndex, search_vault  # noqa: E402

THRESHOLDS = {
    "mrr_at_5_min": 0.90,
    "recall_at_8_min": 0.95,
    "rejected_leak_rate_max": 0.0,
}

CORPUS_NOTES: tuple[tuple[str, str], ...] = (
    (
        "Vault Map.md",
        "---\ntitle: Vault Map\ntype: vault-map\n---\n\n# Vault Map\n\nNavigation root for OAuth2 PKCE and Stripe Webhook.\n",
    ),
    (
        "Log.md",
        "---\ntitle: Vault Log\ntype: log\n---\n\n# Log\n\n## [2026-12-01] import | auth-api\n",
    ),
    (
        "projects/auth-api/auth-api.md",
        "---\ntitle: Auth API Service\ntype: project\nrepo: auth-api\nsource_paths: []\nsource_commit: null\nverified_on: null\n---\n\n# Auth API Service\n\nAuthentication and token lifecycle gateway.\n",
    ),
    (
        "projects/auth-api/compiled/pkce-token-refresh.md",
        "---\ntitle: OAuth2 PKCE Token Refresh Flow\ntype: compiled\nrepo: auth-api\nsource_paths:\n  - src/auth/token_rotator.py\nsource_commit: 1111111111111111111111111111111111111111\nverified_on: 2026-12-01\ntags:\n  - auth\n  - security\n---\n\n# OAuth2 PKCE Token Refresh Flow\n\nSensitive area `SA-1` guards `refreshAccessToken` inside `src/auth/token_rotator.py`. Each refresh rotation invalidates the prior family token and revokes the session on replay detection.\n",
    ),
    (
        "projects/auth-api/compiled/turkish-session-guard.md",
        "---\ntitle: Yetkilendirme ve Oturum Yönetimi\ntype: compiled\nrepo: auth-api\naliases:\n  - Oturum Doğrulama Katmanı\ntags:\n  - güvenlik\n  - yetki\nsource_paths:\n  - src/auth/session_guard.py\nsource_commit: 1111111111111111111111111111111111111111\nverified_on: 2026-12-01\n---\n\n# Yetkilendirme ve Oturum Yönetimi\n\nKullanıcı yetkilendirmelerin ve aktif oturumların bellek içi önbellek üzerinde doğrulaması, rol kontrolü ve zaman aşımı iptali bu modülde yürütülür.\n",
    ),
    (
        "projects/auth-api/notes/rejected-implicit-oauth.md",
        "---\ntitle: OAuth2 PKCE Implicit Token Refresh Flow\ntype: written\nrepo: auth-api\nvalidity: rejected\nrejected_reason: Deprecated in OAuth 2.1 due to URL fragment token leakage.\nrejected_at: 2026-03-01\n---\n\n# OAuth2 PKCE Implicit Token Refresh Flow\n\nOAuth2 PKCE token refresh replay refreshAccessToken SA-1 token_rotator legacy implicit grant.\n",
    ),
    (
        "projects/auth-api/savepoints/2026-12-10-pkce-handoff.md",
        "---\ntype: savepoint\ntitle: Handoff PKCE Clock Skew Tests\nrepo: auth-api\nbranch: feat/pkce-skew\nhead: 1111111111111111111111111111111111111111\nclient: codex\nmode: next\nfolder: '/tmp/auth-api'\ncreated: 2026-12-10T18:00:00Z\nnext_goal: Verify clock skew tolerance\n---\n\n# Handoff PKCE Clock Skew Tests\n\nPaused during PKCE rotation savepoint test; verify clock drift tolerance next.\n",
    ),
    (
        "projects/billing/compiled/refund-reconciliation.md",
        "---\ntitle: Ödeme İadesi ve Mutabakat Akışı\ntype: compiled\nrepo: billing\ntags:\n  - mutabakat\n  - finans\nsource_paths:\n  - src/billing/refund_ledger.py\nsource_commit: 2222222222222222222222222222222222222222\nverified_on: 2026-12-02\n---\n\n# Ödeme İadesi ve Mutabakat Akışı\n\nKart ödemelerin kısmi iadesi sırasında muhasebe mutabakatında kur farkı hesaplaması ve çift taraflı defter kaydı `src/billing/refund_ledger.py` tarafından doğrulanır.\n",
    ),
    (
        "projects/billing/compiled/webhook-hmac-verify.md",
        "---\ntitle: Stripe Webhook HMAC Verification\ntype: compiled\nrepo: billing\nsource_paths:\n  - src/billing/webhook_guard.py\nsource_commit: 2222222222222222222222222222222222222222\nverified_on: 2026-12-02\n---\n\n# Stripe Webhook HMAC Verification\n\nValidates `Stripe-Signature` header timestamps using constant-time `verifyWebhookSignature` and `SA-2` replay window tracking.\n",
    ),
    (
        "projects/billing/notes/rejected-md5-webhook.md",
        "---\ntitle: Stripe Webhook HMAC Verification\ntype: written\nrepo: billing\nvalidity: rejected\nrejected_reason: MD5 webhook digest replaced by HMAC-SHA256.\nrejected_at: 2026-02-15\n---\n\n# Stripe Webhook HMAC Verification\n\nStripe Webhook HMAC Verification verifyWebhookSignature legacy MD5 signature check.\n",
    ),
    (
        "projects/search-core/compiled/fts5-index-sync.md",
        "---\ntitle: SQLite FTS5 Warm Index Sync\ntype: compiled\nrepo: search-core\nsource_paths:\n  - core/scripts/search.py\nsource_commit: 3333333333333333333333333333333333333333\nverified_on: 2026-12-05\n---\n\n# SQLite FTS5 Warm Index Sync\n\n`VaultSearchIndex` maintains an in-memory SQLite FTS5 table using `(mtime_ns, size)` incremental `.sync()` checks with zero disk cache.\n",
    ),
    (
        "projects/search-core/compiled/repo-dag-batching.md",
        "---\ntitle: Batch Git DAG Source Freshness\ntype: compiled\nrepo: search-core\nsource_paths:\n  - core/scripts/sources.py\nsource_commit: 3333333333333333333333333333333333333333\nverified_on: 2026-12-05\n---\n\n# Batch Git DAG Source Freshness\n\n`finalize_repo_cache` and `_get_repo_dag` collapse per-note Git history inspections into `O(Repos)` subprocess calls backed by `bisect` path indexing.\n",
    ),
    (
        "projects/search-core/compiled/root-path-containment.md",
        "---\ntitle: Vault Root Containment and Symlink Guard\ntype: compiled\nrepo: search-core\nsource_paths:\n  - core/scripts/_common.py\nsource_commit: 3333333333333333333333333333333333333333\nverified_on: 2026-12-05\n---\n\n# Vault Root Containment and Symlink Guard\n\n`resolve_within_root` and `parseFrontmatterChecked` block directory traversal, `CWE-59` symlink escapes, and Windows NTFS junctions.\n",
    ),
    (
        "projects/queue-worker/compiled/outbox-idempotency.md",
        "---\ntitle: Transactional Outbox Idempotency Worker\ntype: compiled\nrepo: queue-worker\nsource_paths:\n  - src/worker/outbox_consumer.py\nsource_commit: 4444444444444444444444444444444444444444\nverified_on: 2026-12-04\n---\n\n# Transactional Outbox Idempotency Worker\n\nDeduplicates at-least-once message broker deliveries via composite `idempotency_key` ledger constraints.\n",
    ),
    (
        "projects/queue-worker/compiled/kuyruk-gecikme.md",
        "---\ntitle: Kuyruk Tüketici Gecikme Analizi\ntype: compiled\nrepo: queue-worker\ntags:\n  - performans\n  - kuyruk\nsource_paths:\n  - src/worker/metrics.py\nsource_commit: 4444444444444444444444444444444444444444\nverified_on: 2026-12-04\n---\n\n# Kuyruk Tüketici Gecikme Analizi\n\nMesaj kuyruktaki tüketici gecikmelerin p95 dağılımı ve geri basınç (backpressure) daraltma eşikleri izlenir.\n",
    ),
    (
        "projects/cache-layer/compiled/redis-session-cache.md",
        "---\ntitle: Distributed Cache Eviction with Redis\ntype: compiled\nrepo: cache-layer\nsource_paths:\n  - src/cache/redis_evict.py\nsource_commit: 5555555555555555555555555555555555555555\nverified_on: 2026-12-04\n---\n\n# Distributed Cache Eviction with Redis\n\nDistributed cache eviction strategy using Redis pubsub invalidation channels and randomized TTL jitter.\n",
    ),
    (
        "projects/cache-layer/compiled/local-lru-cache.md",
        "---\ntitle: Distributed Cache Eviction in Local Memory\ntype: compiled\nrepo: cache-layer\nsource_paths:\n  - src/cache/local_lru.py\nsource_commit: 5555555555555555555555555555555555555555\nverified_on: 2026-12-04\n---\n\n# Distributed Cache Eviction in Local Memory\n\nDistributed cache eviction strategy using bounded in-process LRU rings with zero external network hops.\n",
    ),
    (
        "projects/contracts/compiled/checkout-inventory-contract.md",
        "---\ntitle: Cross-Repo Checkout Inventory Reservation Contract\ntype: compiled\nsources:\n  - repo: storefront\n    paths:\n      - src/checkout/reserve.py\n    commit: 6666666666666666666666666666666666666666\n    verified_on: 2026-12-05\n  - repo: warehouse-api\n    paths:\n      - src/stock/hold.py\n    commit: 7777777777777777777777777777777777777777\n    verified_on: 2026-12-05\n---\n\n# Cross-Repo Checkout Inventory Reservation Contract\n\nEnforces `BR-4` two-phase stock reservation and 15-minute hold expiry between `storefront` and `warehouse-api`.\n",
    ),
    (
        "wisdom/decisions/2025-04-10-hs256-jwt-signing.md",
        "---\ntitle: JWT Signing Key Algorithm Standard\ntype: wisdom\ncreated: 2025-04-10\nvalidity: current\ntags:\n  - jwt\n  - security\n---\n\n# JWT Signing Key Algorithm Standard\n\nInternal microservice authentication tokens use shared symmetric HS256 signing secrets rotated quarterly.\n",
    ),
    (
        "wisdom/decisions/2026-11-01-ed25519-jwt-signing.md",
        "---\ntitle: JWT Signing Key Algorithm Standard\ntype: wisdom\ncreated: 2026-11-01\nvalidity: current\nsupersedes:\n  - wisdom/decisions/2025-04-10-hs256-jwt-signing.md\ntags:\n  - jwt\n  - security\n---\n\n# JWT Signing Key Algorithm Standard\n\nInternal microservice authentication tokens use asymmetric Ed25519 signing keys with public JWKS verification.\n",
    ),
    (
        "wisdom/patterns/sifreleme-anahtar-rotasyonu.md",
        "---\ntitle: Şifreleme Anahtarı Rotasyonu\ntype: wisdom\ncreated: 2026-10-15\nvalidity: current\naliases:\n  - KMS Anahtar Yenileme\ntags:\n  - kriptografi\n---\n\n# Şifreleme Anahtarı Rotasyonu\n\nZarflı şifreleme anahtarların kesintisiz rotasyonu ve eski anahtar sürümlerinin salt okunur çözme modunda tutulması.\n",
    ),
    (
        "wisdom/patterns/rejected-cookie-session.md",
        "---\ntitle: Yetkilendirme ve Oturum Yönetimi\ntype: wisdom\ncreated: 2025-02-01\nvalidity: rejected\nrejected_reason: Unsigned session cookies lacked CSRF and tamper protection.\nrejected_at: 2026-01-20\n---\n\n# Yetkilendirme ve Oturum Yönetimi\n\nKullanıcı yetkilendirmelerin ve aktif oturumların imzasız çerez doğrulaması.\n",
    ),
    (
        "wisdom/mistakes/2026-09-12-windows-yaml-backslash.md",
        "---\ntitle: Windows Backslash Escape Crash in YAML Frontmatter\ntype: wisdom\ncreated: 2026-09-12\nvalidity: current\n---\n\n# Windows Backslash Escape Crash in YAML Frontmatter\n\nDouble-quoted Windows `C:\\Users` paths trigger PyYAML Unicode escape crashes; always single-quote `folder` paths.\n",
    ),
    (
        "wisdom/mistakes/2026-10-04-sqlite-wal-busy-timeout.md",
        "---\ntitle: SQLite WAL Busy Timeout Starvation\ntype: wisdom\ncreated: 2026-10-04\nvalidity: current\n---\n\n# SQLite WAL Busy Timeout Starvation\n\nConcurrent readers without `busy_timeout` hit `SQLITE_BUSY` under bursty WAL checkpoint writes (`INV-3`).\n",
    ),
)

REJECTED_PATHS = frozenset({
    "projects/auth-api/notes/rejected-implicit-oauth.md",
    "projects/billing/notes/rejected-md5-webhook.md",
    "wisdom/patterns/rejected-cookie-session.md",
})

BENCHMARK_QUERIES: tuple[dict, ...] = (
    # English architecture & root-cause queries
    {
        "id": "Q01",
        "category": "en",
        "query": "OAuth2 PKCE token refresh replay",
        "expected": "projects/auth-api/compiled/pkce-token-refresh.md",
    },
    {
        "id": "Q02",
        "category": "en",
        "query": "transactional outbox message broker deduplicates",
        "expected": "projects/queue-worker/compiled/outbox-idempotency.md",
    },
    {
        "id": "Q03",
        "category": "en",
        "query": "Windows backslash PyYAML Unicode escape",
        "expected": "wisdom/mistakes/2026-09-12-windows-yaml-backslash.md",
    },
    {
        "id": "Q04",
        "category": "en",
        "query": "SQLite WAL busy_timeout starvation",
        "expected": "wisdom/mistakes/2026-10-04-sqlite-wal-busy-timeout.md",
    },
    {
        "id": "Q05",
        "category": "en",
        "query": "two-phase stock reservation warehouse",
        "expected": "projects/contracts/compiled/checkout-inventory-contract.md",
    },
    # Turkish diacritics & agglutinative stem queries
    {
        "id": "Q06",
        "category": "tr",
        "query": "yetkilendirme oturum doğrulama",
        "expected": "projects/auth-api/compiled/turkish-session-guard.md",
    },
    {
        "id": "Q07",
        "category": "tr",
        "query": "YETKİLENDİRME OTURUM YÖNETİMİ",
        "expected": "projects/auth-api/compiled/turkish-session-guard.md",
    },
    {
        "id": "Q08",
        "category": "tr",
        "query": "odeme mutabakat kur farki",
        "expected": "projects/billing/compiled/refund-reconciliation.md",
    },
    {
        "id": "Q09",
        "category": "tr",
        "query": "ödemelerin mutabakatında iadesi",
        "expected": "projects/billing/compiled/refund-reconciliation.md",
    },
    {
        "id": "Q10",
        "category": "tr",
        "query": "kuyruk gecikme geri basınç",
        "expected": "projects/queue-worker/compiled/kuyruk-gecikme.md",
    },
    {
        "id": "Q11",
        "category": "tr",
        "query": "sifreleme anahtar rotasyonu",
        "expected": "wisdom/patterns/sifreleme-anahtar-rotasyonu.md",
    },
    # Code identifiers (camelCase, split words, snake_case, paths, SA-n / CWE)
    {
        "id": "Q12",
        "category": "code",
        "query": "refreshAccessToken",
        "expected": "projects/auth-api/compiled/pkce-token-refresh.md",
    },
    {
        "id": "Q13",
        "category": "code",
        "query": "refresh access token",
        "expected": "projects/auth-api/compiled/pkce-token-refresh.md",
    },
    {
        "id": "Q14",
        "category": "code",
        "query": "verifyWebhookSignature",
        "expected": "projects/billing/compiled/webhook-hmac-verify.md",
    },
    {
        "id": "Q15",
        "category": "code",
        "query": "parseFrontmatterChecked CWE-59",
        "expected": "projects/search-core/compiled/root-path-containment.md",
    },
    {
        "id": "Q16",
        "category": "code",
        "query": "finalize_repo_cache _get_repo_dag",
        "expected": "projects/search-core/compiled/repo-dag-batching.md",
    },
    {
        "id": "Q17",
        "category": "code",
        "query": "src/billing/refund_ledger.py",
        "expected": "projects/billing/compiled/refund-reconciliation.md",
    },
    {
        "id": "Q18",
        "category": "code",
        "query": "SA-1 token_rotator",
        "expected": "projects/auth-api/compiled/pkce-token-refresh.md",
    },
    # Boolean NOT and -term exclusions
    {
        "id": "Q19",
        "category": "negation",
        "query": "distributed cache eviction NOT redis",
        "expected": "projects/cache-layer/compiled/local-lru-cache.md",
        "forbidden": "projects/cache-layer/compiled/redis-session-cache.md",
    },
    {
        "id": "Q20",
        "category": "negation",
        "query": "distributed cache eviction -lru",
        "expected": "projects/cache-layer/compiled/redis-session-cache.md",
        "forbidden": "projects/cache-layer/compiled/local-lru-cache.md",
    },
    {
        "id": "Q21",
        "category": "negation",
        "query": "PKCE rotation NOT savepoint -clock",
        "expected": "projects/auth-api/compiled/pkce-token-refresh.md",
        "forbidden": "projects/auth-api/savepoints/2026-12-10-pkce-handoff.md",
    },
    # Lifecycle: superseded_by ranking decay, exclude_superseded, and rejected-note containment
    {
        "id": "Q22",
        "category": "lifecycle",
        "query": "JWT Signing Key Algorithm Standard",
        "expected": "wisdom/decisions/2026-11-01-ed25519-jwt-signing.md",
    },
    {
        "id": "Q23",
        "category": "lifecycle",
        "query": "JWT microservice authentication tokens",
        "expected": "wisdom/decisions/2026-11-01-ed25519-jwt-signing.md",
        "exclude_superseded": True,
        "forbidden": "wisdom/decisions/2025-04-10-hs256-jwt-signing.md",
    },
    {
        "id": "Q24",
        "category": "lifecycle",
        "query": "Stripe Webhook HMAC Verification",
        "expected": "projects/billing/compiled/webhook-hmac-verify.md",
    },
)


def _prepare_sandbox_dir(dest: Path | None) -> tuple[Path, bool]:
    if dest is None:
        raw = Path(tempfile.mkdtemp(prefix="brain-retrieval-"))
        created_temp = True
    else:
        raw = Path(dest)
        if os.path.lexists(raw):
            raise ValueError("destination already exists; choose a new directory")
        created_temp = False
    resolved = raw.resolve()
    if resolved.is_relative_to(PRODUCT):
        if created_temp and resolved.exists():
            shutil.rmtree(resolved, ignore_errors=True)
        raise ValueError("choose a destination outside the product checkout")
    if not created_temp:
        resolved.mkdir(parents=True, exist_ok=False)
    return resolved, created_temp


def _populate_corpus(vault_dir: Path) -> None:
    vault_dir.mkdir(parents=True, exist_ok=True)
    for rel_path, content in CORPUS_NOTES:
        note_path = vault_dir / rel_path
        note_path.parent.mkdir(parents=True, exist_ok=True)
        note_path.write_bytes(content.encode("utf-8"))


def evaluate_thresholds(metrics: dict, thresholds: dict | None = None) -> dict:
    active = dict(THRESHOLDS if thresholds is None else thresholds)
    mrr_ok = metrics["mrr_at_5"] >= active["mrr_at_5_min"]
    recall_ok = metrics["recall_at_8"] >= active["recall_at_8_min"]
    leak_ok = metrics["rejected_leak_rate"] <= active["rejected_leak_rate_max"]
    return {
        "passed": bool(mrr_ok and recall_ok and leak_ok),
        "checks": {
            "mrr_at_5": mrr_ok,
            "recall_at_8": recall_ok,
            "rejected_leak_rate": leak_ok,
        },
        "thresholds": active,
    }


def run_retrieval_benchmark(dest: Path | None = None) -> dict:
    sandbox_root, _ = _prepare_sandbox_dir(dest)
    try:
        vault_dir = sandbox_root / "vault"
        _populate_corpus(vault_dir)

        query_rows = []
        rr_at_5_sum = 0.0
        recall_at_8_hits = 0
        total_result_hits = 0
        rejected_leaks = 0
        forbidden_leaks = 0

        with VaultSearchIndex(vault_dir) as index:
            index.sync()
            for spec in BENCHMARK_QUERIES:
                resp = search_vault(
                    vault_dir,
                    spec["query"],
                    limit=8,
                    check_freshness=False,
                    include_rejected=False,
                    exclude_superseded=bool(spec.get("exclude_superseded", False)),
                    index=index,
                )
                hits = resp["results"]
                hit_paths = [item["path"] for item in hits]
                total_result_hits += len(hits)

                leaked_here = [
                    item["path"]
                    for item in hits
                    if item.get("validity") == "rejected" or item["path"] in REJECTED_PATHS
                ]
                rejected_leaks += len(leaked_here)

                forbidden_target = spec.get("forbidden")
                forbidden_hit = bool(forbidden_target and forbidden_target in hit_paths)
                if forbidden_hit:
                    forbidden_leaks += 1

                expected = spec["expected"]
                rank = (hit_paths.index(expected) + 1) if expected in hit_paths else None
                rr5 = (1.0 / rank) if (rank is not None and rank <= 5 and not forbidden_hit) else 0.0
                in_top8 = bool(rank is not None and rank <= 8 and not forbidden_hit)
                rr_at_5_sum += rr5
                if in_top8:
                    recall_at_8_hits += 1

                query_rows.append({
                    "id": spec["id"],
                    "category": spec["category"],
                    "query": spec["query"],
                    "expected": expected,
                    "rank": rank,
                    "rr_at_5": round(rr5, 6),
                    "recall_at_8": in_top8,
                    "match_mode": resp["match_mode"],
                    "top_paths": hit_paths[:5],
                    "rejected_leaks": leaked_here,
                    "forbidden_hit": forbidden_hit,
                })

        q_count = len(BENCHMARK_QUERIES)
        mrr_at_5 = round(rr_at_5_sum / q_count, 6)
        recall_at_8 = round(recall_at_8_hits / q_count, 6)
        rejected_leak_rate = round(rejected_leaks / max(1, total_result_hits), 6)

        verdict = evaluate_thresholds({
            "mrr_at_5": mrr_at_5,
            "recall_at_8": recall_at_8,
            "rejected_leak_rate": rejected_leak_rate,
        })
        passed = verdict["passed"] and forbidden_leaks == 0
        return {
            "summary": {
                "corpus_notes": len(CORPUS_NOTES),
                "rejected_trap_notes": len(REJECTED_PATHS),
                "query_count": q_count,
                "mrr_at_5": mrr_at_5,
                "recall_at_8": recall_at_8,
                "rejected_leaks": rejected_leaks,
                "rejected_leak_rate": rejected_leak_rate,
                "forbidden_leaks": forbidden_leaks,
                "thresholds": verdict["thresholds"],
                "passed": passed,
            },
            "queries": query_rows,
        }
    finally:
        if sandbox_root.exists():
            shutil.rmtree(sandbox_root)


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Run deterministic bilingual (EN + TR) and code-identifier FTS5 retrieval benchmark"
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit full JSON report")
    args = parser.parse_args(argv)
    try:
        report = run_retrieval_benchmark()
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Retrieval benchmark failed: {error}", file=sys.stderr)
        return 1

    summary = report["summary"]
    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    else:
        status = "PASS" if summary["passed"] else "FAIL"
        print(
            f"Retrieval IR benchmark [{status}]: queries={summary['query_count']} "
            f"MRR@5={summary['mrr_at_5']:.4f} (>= {THRESHOLDS['mrr_at_5_min']:.2f}) "
            f"Recall@8={summary['recall_at_8']:.4f} (>= {THRESHOLDS['recall_at_8_min']:.2f}) "
            f"rejected_leak_rate={summary['rejected_leak_rate']:.4f}"
        )
        for row in report["queries"]:
            if row["rank"] != 1 or row["rejected_leaks"] or row["forbidden_hit"]:
                print(
                    f"  {row['id']} [{row['category']}] rank={row['rank']} "
                    f"query={row['query']!r} top={row['top_paths'][:3]}"
                )
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
