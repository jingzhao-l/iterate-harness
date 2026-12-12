// Appearance & input workbench. The engine already supported themes, output
// styles, keybindings and voice mode, but neither the CLI nor the console
// exposed them together: a malformed custom theme silently vanished, a
// keybinding could name a nonexistent action and do nothing, and voice mode
// could be enabled in a build without STT with the reason hidden in the REPL.
// This page is the console projection of `ih appearance`; both share the same
// read-only server model and the same write validations.

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import {
  activeSelectionMissing,
  appearanceHeadline,
  bindingKeys,
  keysForAction,
  problemLabel,
  surfaceLabel,
  themePreviewStyle,
  visibleActions,
  voiceHeadline,
} from "../appearance";
import { useWebUi } from "../store";
import type { AppearanceBindingRow, AppearanceView } from "../types";

function CopyButton({ text }: { text: string }): React.JSX.Element {
  const pushToast = useWebUi((state) => state.pushToast);
  const [copied, setCopied] = useState(false);
  return (
    <button
      className="btn small"
      type="button"
      disabled={!text}
      onClick={() => {
        if (!navigator.clipboard?.writeText) {
          pushToast("error", "无法写入剪贴板，请手动选择文本");
          return;
        }
        void navigator.clipboard
          .writeText(text)
          .then(() => {
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          })
          .catch(() => pushToast("error", "无法写入剪贴板，请手动选择文本"));
      }}
    >
      {copied ? "已复制" : "复制"}
    </button>
  );
}

export default function Appearance(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const pushToast = useWebUi((state) => state.pushToast);
  const [view, setView] = useState<AppearanceView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [newKey, setNewKey] = useState("");
  const [newAction, setNewAction] = useState("quit");

  const load = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      setView(await api.appearance(projectRoot));
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      setError(message);
      pushToast("error", `读取外观设置失败：${message}`);
    } finally {
      setLoading(false);
    }
  }, [projectRoot, pushToast]);

  useEffect(() => {
    void load();
  }, [load]);

  const run = async (label: string, work: () => Promise<{ message: string }>): Promise<void> => {
    setBusy(label);
    try {
      const result = await work();
      pushToast("success", result.message);
      await load();
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      pushToast("error", `${label}失败：${message}`);
    } finally {
      setBusy(null);
    }
  };

  const actions = useMemo(
    () => (view ? visibleActions(view, query) : []),
    [view, query],
  );

  if (loading && !view) {
    return (
      <div className="loading-block">
        <span className="spinner" /> 加载外观与输入…
      </div>
    );
  }

  if (error && !view) {
    return (
      <section className="panel">
        <h2>外观与输入</h2>
        <p className="error-text">读取失败：{error}</p>
        <button className="btn" onClick={() => void load()}>
          重试
        </button>
      </section>
    );
  }

  if (!view) return <></>;

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>外观与输入</h1>
          <p className="muted">
            主题、输出样式、按键与语音的生效状态集中在这里。自定义主题与样式放在
            <code> {view.themes.directory} </code>；按键写入
            <code> {view.keybindings.path} </code>。
          </p>
          <p className="muted small">{appearanceHeadline(view)}</p>
        </div>
        <div className="page-actions">
          <button className="btn" onClick={() => void load()} disabled={loading}>
            {loading ? "刷新中…" : "刷新"}
          </button>
          <button
            className="btn"
            onClick={() =>
              void run("切换语音", () =>
                api.setAppearanceVoice(!view.voice.enabled, projectRoot),
              )
            }
            disabled={busy !== null}
          >
            {view.voice.enabled ? "关闭语音" : "开启语音"}
          </button>
        </div>
      </header>

      {activeSelectionMissing(view) && (
        <section className="panel">
          <h2>当前选择已失效</h2>
          <p className="warn-text">
            当前主题或输出样式不存在。请从下方重新选择；无效的配置会让界面回退到默认值。
          </p>
        </section>
      )}

      {view.problems.length > 0 && (
        <section className="panel">
          <h2>需要处理的问题</h2>
          <ul className="problem-list">
            {view.problems.map((problem) => (
              <li
                key={`${problem.section}:${problem.kind}:${problem.target}`}
                className="warn-text"
              >
                <strong>{problemLabel(problem.kind)}</strong>：{problem.detail}
                {problem.remedy && (
                  <div className="remedy-row">
                    <code className="remedy">{problem.remedy}</code>
                    <CopyButton text={problem.remedy} />
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="panel">
        <div className="panel-head">
          <h2>主题</h2>
          <span className="muted small">
            {view.themes.available.length} 个 · 自定义 {view.themes.custom_count}
          </span>
        </div>
        <p className="muted small mono">目录：{view.themes.directory}</p>
        <div className="theme-grid">
          {view.themes.available.map((theme) => (
            <div
              key={theme.name}
              className={`theme-card${theme.active ? " active" : ""}`}
            >
              <div className="theme-preview" style={themePreviewStyle(theme)}>
                <span style={{ color: theme.colors.primary }}>◆</span>
                <span style={{ color: theme.colors.success }}>✓</span>
                <span style={{ color: theme.colors.warning }}>!</span>
                <span style={{ color: theme.colors.error }}>✗</span>
                <span style={{ color: theme.colors.info }}>i</span>
              </div>
              <div className="theme-meta">
                <strong>{theme.name}</strong>
                <span className="muted small">
                  {theme.source === "user" ? "自定义" : "内置"} · 边框{" "}
                  {theme.border_style}
                </span>
              </div>
              <button
                className="btn small"
                disabled={theme.active || busy !== null}
                onClick={() =>
                  void run("切换主题", () =>
                    api.setAppearanceTheme(theme.name, projectRoot),
                  )
                }
              >
                {theme.active ? "使用中" : "使用"}
              </button>
            </div>
          ))}
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>输出样式</h2>
          <span className="muted small">
            {view.output_styles.available.length} 个 · 自定义{" "}
            {view.output_styles.custom_count}
          </span>
        </div>
        <p className="muted small mono">目录：{view.output_styles.directory}</p>
        <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>样式</th>
                <th>来源</th>
                <th>字符数</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {view.output_styles.available.map((style) => (
                <tr key={style.name}>
                  <td className="mono">{style.name}</td>
                  <td>{style.source === "user" ? "自定义" : "内置"}</td>
                  <td>{style.chars}</td>
                  <td>
                    <button
                      className="btn small"
                      disabled={style.active || busy !== null}
                      onClick={() =>
                        void run("切换输出样式", () =>
                          api.setAppearanceOutputStyle(style.name, projectRoot),
                        )
                      }
                    >
                      {style.active ? "使用中" : "使用"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>语音</h2>
          <span className={view.voice.available ? "muted small" : "warn-text small"}>
            {voiceHeadline(view)}
          </span>
        </div>
        <p className="muted small">
          提供方 {view.voice.provider}
          {view.voice.recorder ? ` · 录音器 ${view.voice.recorder}` : " · 未找到录音器"}
        </p>
        <p className="muted">{view.voice.reason}</p>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>按键</h2>
          <span className="muted small">{view.keybindings.actions.length} 个动作</span>
        </div>
        <div className="filter-row">
          <input
            type="search"
            value={query}
            placeholder="按动作 / 描述 / 按键搜索"
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>动作</th>
                <th>按键</th>
                <th>生效界面</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {actions.map((row: AppearanceBindingRow) => (
                <tr key={row.id}>
                  <td>
                    <strong>{row.label}</strong>
                    <div className="muted small mono">{row.id}</div>
                  </td>
                  <td className="mono">
                    {bindingKeys(row)}
                    {row.custom && <span className="muted small"> · 自定义</span>}
                  </td>
                  <td>{surfaceLabel(row.supported_in)}</td>
                  <td>
                    {row.keys
                      .filter((key) => key in view.keybindings.overrides)
                      .map((key) => (
                        <button
                          key={key}
                          className="btn small danger"
                          disabled={busy !== null}
                          onClick={() =>
                            void run("移除按键", () =>
                              api.unbindAppearanceKey(key, projectRoot),
                            )
                          }
                        >
                          移除 {key}
                        </button>
                      ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="filter-row bind-row">
          <input
            type="text"
            value={newKey}
            placeholder="新按键，例如 ctrl+shift+p"
            onChange={(event) => setNewKey(event.target.value)}
          />
          <select
            value={newAction}
            onChange={(event) => setNewAction(event.target.value)}
          >
            {view.keybindings.actions.map((row) => (
              <option key={row.id} value={row.id}>
                {row.label}（{row.id}）
              </option>
            ))}
          </select>
          <button
            className="btn"
            disabled={busy !== null || !newKey.trim()}
            onClick={() =>
              void run("绑定按键", async () => {
                const result = await api.bindAppearanceKey(
                  newKey.trim(),
                  newAction,
                  projectRoot,
                );
                setNewKey("");
                return result;
              })
            }
          >
            绑定
          </button>
        </div>
        <p className="muted small">
          当前快捷键：
          {keysForAction(view, "clear").join(" / ") || "未绑定"} 清屏 ·{" "}
          {keysForAction(view, "toggle_vim").join(" / ") || "未绑定"} Vim ·{" "}
          {keysForAction(view, "toggle_voice").join(" / ") || "未绑定"} 语音 ·{" "}
          {keysForAction(view, "tasks").join(" / ") || "未绑定"} 任务。
          非执行为空的动作只会在对应终端生效。
        </p>
      </section>
    </div>
  );
}
