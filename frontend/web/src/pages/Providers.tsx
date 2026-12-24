// Provider & auth workbench (design §17.3 P25). Provider profiles and
// credentials are the most security-sensitive configuration surface, yet there
// was no read-only place to see which profile is active, what model/base URL
// it resolves to after env overrides, where its credential comes from, or why
// an auth source reports missing (including profile-scoped credential slots
// masked by a provider-level key). This page is the console projection of
// `ih provider status|validate`: secrets are never returned, only source
// labels, storage namespaces, validation problems and copyable remedies.

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import {
  authStateBadgeClass,
  authStateLabel,
  credentialSourceLabel,
  orderedProfiles,
  profileOriginLabel,
  providerFixCommand,
  providerHeadline,
  providerSeverityBadgeClass,
  providerSeverityLabel,
  sortedProviderProblems,
} from "../providers";
import { useWebUi } from "../store";
import type { ProviderProblem, ProviderProfileRow, ProviderView } from "../types";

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
      disabled={!text}
    >
      {copied ? "已复制" : label}
    </button>
  );
}

function ProblemItem({ problem }: { problem: ProviderProblem }): React.JSX.Element {
  return (
    <li>
      <span className={providerSeverityBadgeClass(problem.severity)}>
        {providerSeverityLabel(problem.severity)}
      </span>{" "}
      <strong>
        {problem.section}/{problem.kind}
      </strong>
      {problem.target && <span className="mono muted"> · {problem.target}</span>}
      ：{problem.detail}
      {problem.remedy && (
        <div className="remedy-row">
          <code className="remedy">{problem.remedy}</code>
          <CopyButton text={problem.remedy} label="复制修复方法" />
        </div>
      )}
    </li>
  );
}

function AuthCell({ row }: { row: ProviderProfileRow }): React.JSX.Element {
  return (
    <>
      <span className={authStateBadgeClass(row.configured, row.auth_state)}>
        {authStateLabel(row.auth_state)}
      </span>
      <div className="muted small">
        {credentialSourceLabel(row.credential_source)}
      </div>
      {row.auth_source && (
        <div className="muted small mono">
          {row.auth_source}
          {row.env_var ? ` · ${row.env_var}` : ""}
        </div>
      )}
      {row.credential_slot && (
        <div className="muted small mono">slot: {row.credential_slot}</div>
      )}
      {!row.configured && row.missing_reason && (
        <div className="warn-text small">{row.missing_reason}</div>
      )}
      {!row.configured && row.remedy && (
        <div className="remedy-row">
          <code className="remedy">{row.remedy}</code>
          <CopyButton text={row.remedy} label="复制修复方法" />
        </div>
      )}
    </>
  );
}

export default function Providers(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const pushToast = useWebUi((state) => state.pushToast);
  const [view, setView] = useState<ProviderView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      setView(await api.providers(projectRoot));
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      setError(message);
      pushToast("error", `读取 Provider 配置失败：${message}`);
    } finally {
      setLoading(false);
    }
  }, [projectRoot, pushToast]);

  useEffect(() => {
    void load();
  }, [load]);

  const profiles = useMemo(
    () => (view ? orderedProfiles(view.profiles) : []),
    [view],
  );
  const problems = useMemo(
    () => (view ? sortedProviderProblems(view.problems) : []),
    [view],
  );

  const header = (
    <div className="page-head">
      <div>
        <h1 className="page-title">Provider 与认证</h1>
        <p className="page-sub">
          Provider profiles、凭证来源与校验问题（与 `ih provider status` / `validate`
          同源；只读，永不回显密钥）
        </p>
        {view && <p className="muted small">{providerHeadline(view)}</p>}
      </div>
      <div className="page-actions">
        <button className="btn" onClick={() => void load()} disabled={loading}>
          {loading ? "读取中…" : "刷新"}
        </button>
      </div>
    </div>
  );

  if (loading && !view) {
    return (
      <>
        {header}
        <div className="loading-block">
          <span className="spinner" /> 加载 Provider 与认证状态…
        </div>
      </>
    );
  }

  if (error && !view) {
    return (
      <>
        {header}
        <section className="panel">
          <p className="empty">读取 Provider 配置失败：{error}</p>
          <button className="btn primary" onClick={() => void load()}>
            重试
          </button>
        </section>
      </>
    );
  }

  if (!view) return <>{header}</>;

  const active = view.active;
  const credentials = view.credentials;
  const summary = view.summary;
  const statusCommand = "ih provider status --json";
  const validateCommand = "ih provider validate --strict --json";

  return (
    <>
      {header}

      {error && <p className="empty">刷新失败（显示上次结果）：{error}</p>}

      <div className="cards">
        <div className="card">
          <div className="k">当前 Profile</div>
          <div className="v small mono">{active.name}</div>
          <div className="muted card-note">
            {active.label}
            {active.valid ? "" : " · 配置无效"}
          </div>
        </div>
        <div className="card">
          <div className="k">生效模型 / 格式</div>
          <div className="v small mono">{active.model || "—"}</div>
          <div className="muted card-note">
            provider {active.provider || "—"} · api_format {active.api_format || "—"}
          </div>
        </div>
        <div className="card">
          <div className="k">认证状态</div>
          <div className="v small">
            <span className={authStateBadgeClass(active.configured, active.auth_state)}>
              {authStateLabel(active.auth_state)}
            </span>
          </div>
          <div className="muted card-note">
            {credentialSourceLabel(active.credential_source)}
            {active.auth_source ? ` · ${active.auth_source}` : ""}
          </div>
        </div>
        <div className="card">
          <div className="k">Profiles</div>
          <div className="v small mono">
            {summary.configured_count} / {summary.profile_count} 已配置
          </div>
          <div className="muted card-note">
            自定义 {summary.custom_count} · 覆盖内置 {summary.override_count}
          </div>
        </div>
        <div className="card">
          <div className="k">问题</div>
          <div className="v small mono">
            {summary.error_count} 错误 / {summary.warning_count} 警告
          </div>
          <div className="muted card-note">
            {summary.problem_count === 0
              ? "Profiles 与凭证配置正常"
              : "查看下方问题与可复制修复方法"}
          </div>
        </div>
        <div className="card">
          <div className="k">凭证存储</div>
          <div className="v small mono">
            {credentials.exists ? credentials.file_mode || "存在" : "无文件"}
          </div>
          <div className="muted card-note">
            {credentials.permissions_ok ? "权限正常" : "权限过宽"} · keyring{" "}
            {credentials.keyring_available ? "可用" : "不可用"}
          </div>
        </div>
      </div>

      <section className="panel">
        <h2>当前生效配置</h2>
        <p className="muted">
          展示应用环境变量覆盖后的实际生效值；环境覆盖只显示变量名，不显示值。
        </p>
        <dl className="permission-facts">
          <div>
            <dt>Profile</dt>
            <dd className="mono">{active.name}</dd>
          </div>
          <div>
            <dt>模型</dt>
            <dd className="mono">{active.model || "—"}</dd>
          </div>
          <div>
            <dt>Provider</dt>
            <dd className="mono">{active.provider || "—"}</dd>
          </div>
          <div>
            <dt>API 格式</dt>
            <dd className="mono">{active.api_format || "—"}</dd>
          </div>
          <div>
            <dt>Base URL</dt>
            <dd className="mono permission-path">
              {active.base_url || "（provider 默认）"}
            </dd>
          </div>
          <div>
            <dt>Auth source</dt>
            <dd className="mono">{active.auth_source || "—"}</dd>
          </div>
          <div>
            <dt>凭证来源</dt>
            <dd>{credentialSourceLabel(active.credential_source)}</dd>
          </div>
          <div>
            <dt>环境变量覆盖</dt>
            <dd className="mono">
              {active.env_overrides.length > 0
                ? active.env_overrides.join(", ")
                : "（无）"}
            </dd>
          </div>
        </dl>
        {!active.configured && (
          <div className="permission-result verdict-denied">
            <div className="permission-result-head">
              <span className="badge severity-critical">
                {authStateLabel(active.auth_state)}
              </span>
              <span className="strong">当前 profile 不可用</span>
            </div>
            {active.missing_reason && (
              <p className="permission-reason">{active.missing_reason}</p>
            )}
            {active.remedy && (
              <div className="remedy-row">
                <code className="remedy">{active.remedy}</code>
                <CopyButton text={active.remedy} label="复制修复方法" />
              </div>
            )}
          </div>
        )}
        <div className="remedy-row">
          <code className="remedy">{statusCommand}</code>
          <CopyButton text={statusCommand} label="复制 CLI 命令" />
        </div>
      </section>

      <section className="panel">
        <h2>配置问题</h2>
        <p className="muted">
          无效 auth_source / API 格式 / base URL、允许模型与当前模型不一致、非法上下文窗口或自动压缩阈值、重复
          credential_slot、缺失或损坏的凭证文件、过宽权限等集中在这里，每条都附可复制修复方法。
        </p>
        {problems.length === 0 ? (
          <p className="empty">没有发现 Provider / 凭证配置问题。</p>
        ) : (
          <ul className="problem-list">
            {problems.map((problem, index) => (
              <li key={`${problem.section}:${problem.kind}:${problem.target}:${index}`}>
                <ProblemItem problem={problem} />
              </li>
            ))}
          </ul>
        )}
        <div className="remedy-row">
          <code className="remedy">{validateCommand}</code>
          <CopyButton text={validateCommand} label="复制校验命令" />
        </div>
      </section>

      <section className="panel">
        <h2>Provider Profiles</h2>
        <p className="muted">
          合并内置与自定义 profile（当前 profile 排在最前）。带 `credential_slot`
          的 profile 只读取自己的凭证槽，不再被 provider 级凭证掩盖为「已配置」。
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Profile</th>
                <th>Provider / 格式</th>
                <th>模型 / Base URL</th>
                <th>认证与凭证</th>
                <th>问题</th>
              </tr>
            </thead>
            <tbody>
              {profiles.map((row) => (
                <tr key={row.name} className={row.active ? "" : "row-dim"}>
                  <td>
                    <strong className="mono">{row.name}</strong>{" "}
                    {row.active && <span className="badge neutral">当前</span>}
                    <div className="muted small">{row.label}</div>
                    <div className="muted small">
                      {profileOriginLabel(row.origin)}
                      {row.credential_slot ? (
                        <span className="mono"> · slot={row.credential_slot}</span>
                      ) : null}
                    </div>
                  </td>
                  <td>
                    <div className="mono small">{row.provider || "—"}</div>
                    <div className="muted small mono">{row.api_format || "—"}</div>
                    <div className="muted small mono">
                      {row.credential_namespace || "—"}
                    </div>
                  </td>
                  <td>
                    <div className="mono small">{row.model || "—"}</div>
                    <div className="muted small mono permission-path">
                      {row.base_url || "（provider 默认）"}
                    </div>
                    {row.allowed_models.length > 0 && (
                      <div className="muted small">
                        允许：{row.allowed_models.join(", ")}
                      </div>
                    )}
                    {(row.context_window_tokens != null ||
                      row.auto_compact_threshold_tokens != null) && (
                      <div className="muted small mono">
                        ctx {row.context_window_tokens ?? "默认"} · compact{" "}
                        {row.auto_compact_threshold_tokens ?? "默认"}
                      </div>
                    )}
                  </td>
                  <td>
                    <AuthCell row={row} />
                    {!row.configured && row.auth_state !== "invalid" && (
                      <div className="remedy-row">
                        <code className="remedy">{providerFixCommand(row)}</code>
                        <CopyButton
                          text={providerFixCommand(row)}
                          label="复制修复命令"
                        />
                      </div>
                    )}
                  </td>
                  <td>
                    {row.valid && row.issues.length === 0 ? (
                      <span className="muted">—</span>
                    ) : (
                      <div className="chip-row">
                        {row.issues.map((issue) => (
                          <span key={issue} className="badge severity-medium mono">
                            {issue}
                          </span>
                        ))}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel">
        <h2>认证源</h2>
        <p className="muted">
          每个内置 API key 认证源读取的环境变量与凭证来源；环境变量仅显示名称。
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Auth source</th>
                <th>环境变量</th>
                <th>命名空间</th>
                <th>状态</th>
                <th>来源</th>
              </tr>
            </thead>
            <tbody>
              {view.auth_sources.map((source) => (
                <tr key={source.auth_source} className={source.active ? "" : "row-dim"}>
                  <td>
                    <span className="mono">{source.auth_source}</span>{" "}
                    {source.active && <span className="badge neutral">当前</span>}
                  </td>
                  <td className="mono small">{source.env_var}</td>
                  <td className="mono small">{source.provider}</td>
                  <td>
                    <span
                      className={
                        source.configured ? "badge green" : "badge amber"
                      }
                    >
                      {source.configured ? "已配置" : "缺失"}
                    </span>
                  </td>
                  <td>{credentialSourceLabel(source.source)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel">
        <h2>凭证存储</h2>
        <p className="muted">
          `credentials.json` 只读检查（不会触发明文迁移）：仅展示命名空间与键名，永不输出凭证值。
        </p>
        <dl className="permission-facts">
          <div>
            <dt>凭证文件</dt>
            <dd className="mono permission-path">{credentials.path}</dd>
          </div>
          <div>
            <dt>存在</dt>
            <dd>{credentials.exists ? "是" : "否"}</dd>
          </div>
          <div>
            <dt>文件权限</dt>
            <dd className="mono">
              {credentials.file_mode || "—"}{" "}
              <span
                className={
                  credentials.permissions_ok ? "badge green" : "badge amber"
                }
              >
                {credentials.permissions_ok ? "正常" : "过宽（建议 600）"}
              </span>
            </dd>
          </div>
          <div>
            <dt>可解析</dt>
            <dd>
              {credentials.corrupted ? (
                <span className="badge severity-critical">损坏</span>
              ) : (
                "是"
              )}
              {credentials.error && (
                <span className="warn-text small"> · {credentials.error}</span>
              )}
            </dd>
          </div>
          <div>
            <dt>Keyring 后端</dt>
            <dd>{credentials.keyring_available ? "可用" : "不可用（使用文件）"}</dd>
          </div>
          <div>
            <dt>已存命名空间</dt>
            <dd className="mono permission-path">
              {credentials.providers.length > 0
                ? credentials.providers.join(", ")
                : "（无）"}
            </dd>
          </div>
          <div>
            <dt>旧版明文</dt>
            <dd>{credentials.legacy_plaintext ? "是（下次访问自动迁移）" : "否"}</dd>
          </div>
          {credentials.undecryptable.length > 0 && (
            <div>
              <dt>无法解密</dt>
              <dd className="mono">
                {credentials.undecryptable
                  .map((item) => `${item.namespace}/${item.key}`)
                  .join(", ")}
              </dd>
            </div>
          )}
        </dl>
        <p className="muted small">
          设置文件：{view.settings_path}（{view.settings_exists ? "已读取" : "不存在"}）·
          读取时间 {view.generated_at.slice(0, 19).replace("T", " ")}
        </p>
      </section>
    </>
  );
}
