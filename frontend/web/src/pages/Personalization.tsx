// Personalization workbench — local environment rules auto-learned from past
// sessions. The engine injects these facts into every system prompt, but
// before this page the store was an undocumented file under
// ~/.iterate-harness/local_rules: a wrong fact silently steered every future
// session with no way to see, export, remove or clear it. The page is the
// console projection of `ih personalization`; both share one server model.

import { useCallback, useEffect, useState } from "react";
import { api, downloadPersonalizationExport } from "../api";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { downloadTextFile } from "../download";
import {
  factsHeadline,
  filterHidesAll,
  formatConfidence,
  problemLabel,
  typeOptions,
  visibleFacts,
} from "../personalization";
import { useWebUi } from "../store";
import type { PersonalizationFact, PersonalizationView } from "../types";

function copyText(text: string, onDone: (ok: boolean) => void): void {
  if (!navigator.clipboard?.writeText) {
    onDone(false);
    return;
  }
  void navigator.clipboard
    .writeText(text)
    .then(() => onDone(true))
    .catch(() => onDone(false));
}

function CopyButton({
  text,
  label = "复制",
}: {
  text: string;
  label?: string;
}): React.JSX.Element {
  const pushToast = useWebUi((state) => state.pushToast);
  const [copied, setCopied] = useState(false);
  return (
    <button
      className="btn small"
      type="button"
      onClick={() =>
        copyText(text, (ok) => {
          if (!ok) {
            pushToast("error", "无法写入剪贴板，请手动选择文本");
            return;
          }
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        })
      }
      disabled={!text}
    >
      {copied ? "已复制" : label}
    </button>
  );
}

export default function Personalization(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const pushToast = useWebUi((state) => state.pushToast);
  const [view, setView] = useState<PersonalizationView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [pendingRemove, setPendingRemove] = useState<PersonalizationFact | null>(
    null,
  );
  const [removing, setRemoving] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [exporting, setExporting] = useState(false);

  const load = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      setView(await api.personalization(projectRoot));
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      setError(message);
      pushToast("error", `读取本地规则失败：${message}`);
    } finally {
      setLoading(false);
    }
  }, [projectRoot, pushToast]);

  useEffect(() => {
    void load();
  }, [load]);

  const confirmRemove = async (): Promise<void> => {
    if (!pendingRemove) return;
    setRemoving(true);
    try {
      const result = await api.removePersonalizationFact(
        pendingRemove.key,
        projectRoot,
      );
      pushToast("success", result.message || "已删除事实");
      setPendingRemove(null);
      await load();
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      pushToast("error", `删除事实失败：${message}`);
    } finally {
      setRemoving(false);
    }
  };

  const confirmClearAll = async (): Promise<void> => {
    setClearing(true);
    try {
      const result = await api.clearPersonalizationFacts(projectRoot);
      pushToast("success", result.message || "已清空本地规则");
      setConfirmClear(false);
      await load();
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      pushToast("error", `清空本地规则失败：${message}`);
    } finally {
      setClearing(false);
    }
  };

  const exportView = async (format: "json" | "markdown"): Promise<void> => {
    setExporting(true);
    try {
      const download = await downloadPersonalizationExport(projectRoot, format);
      downloadTextFile(download.filename, download.text, download.contentType);
      pushToast("success", `已导出 ${download.filename}`);
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      pushToast("error", `导出失败：${message}`);
    } finally {
      setExporting(false);
    }
  };

  if (loading && !view) {
    return (
      <div className="loading-block">
        <span className="spinner" /> 加载本地规则…
      </div>
    );
  }

  if (error && !view) {
    return (
      <section className="panel">
        <h2>本地规则</h2>
        <p className="error-text">读取失败：{error}</p>
        <button className="btn" onClick={() => void load()}>
          重试
        </button>
      </section>
    );
  }

  if (!view) return <></>;

  const facts = visibleFacts(view, query, typeFilter);
  const types = typeOptions(view);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>个性化 · 本地规则</h1>
          <p className="muted">
            从历史会话自动学习的本机环境事实，会被注入每次运行的提示词。
            这里可以核对、导出、逐条删除或整体清空；删除后
            <code> rules.md </code>会按剩余事实重建。
          </p>
          <p className="muted small">
            {factsHeadline(view)}
            {view.last_updated ? ` · 最近更新 ${view.last_updated}` : ""}
          </p>
        </div>
        <div className="page-actions">
          <button className="btn" onClick={() => void load()} disabled={loading}>
            {loading ? "刷新中…" : "刷新"}
          </button>
          <button
            className="btn"
            onClick={() => void exportView("json")}
            disabled={exporting}
          >
            导出 JSON
          </button>
          <button
            className="btn"
            onClick={() => void exportView("markdown")}
            disabled={exporting}
          >
            导出 Markdown
          </button>
          <button
            className="btn danger"
            onClick={() => setConfirmClear(true)}
            disabled={!view.exists || clearing}
          >
            清空全部事实
          </button>
        </div>
      </header>

      {view.problems.length > 0 && (
        <section className="panel">
          <h2>需要处理的问题</h2>
          <ul className="problem-list">
            {view.problems.map((problem) => (
              <li key={`${problem.kind}:${problem.detail}`} className="warn-text">
                <strong>{problemLabel(problem.kind)}</strong>：{problem.detail}
                {problem.remedy && (
                  <div className="remedy-row">
                    <code className="remedy">{problem.remedy}</code>
                    <CopyButton text={problem.remedy} label="复制修复方法" />
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="panel">
        <div className="panel-head">
          <h2>已学习的事实</h2>
          <span className="muted small">
            {view.facts.length} 条 · {view.by_type.length} 类
          </span>
        </div>
        <div className="filter-row">
          <input
            type="search"
            value={query}
            placeholder="按类型 / 标签 / 值 / key 搜索"
            onChange={(event) => setQuery(event.target.value)}
          />
          <select
            value={typeFilter}
            onChange={(event) => setTypeFilter(event.target.value)}
          >
            <option value="">全部类型</option>
            {types.map((item) => (
              <option key={item.type} value={item.type}>
                {item.label}（{item.count}）
              </option>
            ))}
          </select>
        </div>

        {view.facts.length === 0 ? (
          <p className="empty">
            尚未学习到任何环境事实。正常使用会话后会自动积累；也可以先运行一次
            <code> ih </code>再回来查看。
          </p>
        ) : facts.length === 0 ? (
          <p className="empty">
            当前筛选没有匹配的事实（共 {view.facts.length} 条）。
            <button
              className="btn small"
              onClick={() => {
                setQuery("");
                setTypeFilter("");
              }}
            >
              清除筛选
            </button>
          </p>
        ) : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>类型</th>
                  <th>标签</th>
                  <th>值</th>
                  <th>置信度</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {facts.map((fact) => (
                  <tr key={fact.key}>
                    <td className="mono">{fact.type}</td>
                    <td>{fact.label}</td>
                    <td className="mono">
                      {fact.value}
                      <div className="muted small">{fact.key}</div>
                    </td>
                    <td>{formatConfidence(fact.confidence)}</td>
                    <td>
                      <button
                        className="btn small danger"
                        onClick={() => setPendingRemove(fact)}
                      >
                        删除
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {filterHidesAll(view, query, typeFilter) && (
          <p className="muted small">
            提示：筛选把 {view.facts.length} 条事实全部隐藏了。
          </p>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>注入的规则文本</h2>
          <span className="muted small">
            {view.injected
              ? `每次提示词注入 ${view.rules_chars} 字符`
              : "当前未注入任何规则"}
          </span>
        </div>
        <p className="muted small mono">
          事实文件：{view.facts_path}
          <br />
          规则文件：{view.rules_path}
        </p>
        {view.rules ? (
          <>
            <pre className="memory-preview mono">{view.rules}</pre>
            <CopyButton text={view.rules} label="复制注入文本" />
          </>
        ) : (
          <p className="empty">没有规则会被注入。</p>
        )}
      </section>

      {pendingRemove && (
        <ConfirmDialog
          title="删除这条环境事实"
          confirmLabel={removing ? "删除中…" : "删除"}
          danger
          busy={removing}
          onCancel={() => setPendingRemove(null)}
          onConfirm={() => void confirmRemove()}
        >
          将删除 <code>{pendingRemove.key}</code>（{pendingRemove.value}
          ），并按剩余事实重建注入文本。此操作不可撤销。
        </ConfirmDialog>
      )}

      {confirmClear && (
        <ConfirmDialog
          title="清空全部本地规则"
          confirmLabel={clearing ? "清空中…" : "清空"}
          danger
          busy={clearing}
          onCancel={() => setConfirmClear(false)}
          onConfirm={() => void confirmClearAll()}
        >
          将删除全部 {view.facts.length} 条已学习事实和 rules.md。下一次会话会从零重新积累；此操作不可撤销。
        </ConfirmDialog>
      )}
    </div>
  );
}
