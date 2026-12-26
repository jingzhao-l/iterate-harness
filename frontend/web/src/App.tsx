// App shell — sidebar navigation + routed pages + toast host + live SSE feed
// (design §17.3 P1–P9). The SSE subscription is started once per project root
// and torn down on unmount to avoid leaked EventSource connections. Every
// routed page is wrapped in an ErrorBoundary so a render crash never blanks
// the whole console. Keyboard shortcuts (design §17 UX):
//   - "g" then a buffer letter jumps to that page (see G_BUFFER_ROUTES)
//   - "/" or Cmd/Ctrl+K: toggle the human-in-the-loop chat panel

import { useEffect, useRef, useState } from "react";
import { Navigate, NavLink, Route, Routes, useNavigate } from "react-router-dom";
import { subscribeToStatus, useWebUi } from "./store";
import Agents from "./pages/Agents";
import Audit from "./pages/Audit";
import ChatPanel from "./components/ChatPanel";
import ErrorBoundary from "./components/ErrorBoundary";
import ThemeToggle from "./components/ThemeToggle";
import BudgetRate from "./pages/BudgetRate";
import Capabilities from "./pages/Capabilities";
import Checkpoints from "./pages/Checkpoints";
import ConfigPage from "./pages/ConfigPage";
import Dashboard from "./pages/Dashboard";
import Diff from "./pages/Diff";
import Doctor from "./pages/Doctor";
import Gate from "./pages/Gate";
import Reports from "./pages/Reports";
import Runs from "./pages/Runs";
import Schedules from "./pages/Schedules";
import Trend from "./pages/Trend";
import Workspaces from "./pages/Workspaces";
import Memory from "./pages/Memory";
import Hooks from "./pages/Hooks";
import Defense from "./pages/Defense";
import Permissions from "./pages/Permissions";
import Validation from "./pages/Validation";
import Skills from "./pages/Skills";
import Mcp from "./pages/Mcp";
import Personalization from "./pages/Personalization";
import Plugins from "./pages/Plugins";
import Appearance from "./pages/Appearance";
import Sandbox from "./pages/Sandbox";
import Providers from "./pages/Providers";
import Sessions from "./pages/Sessions";
import Teams from "./pages/Teams";

const NAV_ITEMS = [
  { to: "/", label: "仪表盘", end: true },
  { to: "/runs", label: "迭代详情", end: false },
  { to: "/workspaces", label: "工作区", end: false },
  { to: "/agents", label: "团队", end: false },
  { to: "/checkpoints", label: "检查点", end: false },
  { to: "/budget", label: "预算与限流", end: false },
  { to: "/config", label: "配置", end: false },
  { to: "/reports", label: "报告", end: false },
  { to: "/trend", label: "趋势", end: false },
  { to: "/diff", label: "运行对比", end: false },
  { to: "/gate", label: "判定闸", end: false },
  { to: "/schedules", label: "定时任务", end: false },
  { to: "/capabilities", label: "能力清单", end: false },
  { to: "/skills", label: "技能", end: false },
  { to: "/plugins", label: "插件", end: false },
  { to: "/appearance", label: "外观与输入", end: false },
  { to: "/mcp", label: "MCP 服务", end: false },
  { to: "/personalization", label: "本地规则", end: false },
  { to: "/validation", label: "验证", end: false },
  { to: "/doctor", label: "自检", end: false },
  { to: "/audit", label: "审计", end: false },
  { to: "/memory", label: "记忆", end: false },
  { to: "/hooks", label: "生命周期钩子", end: false },
  { to: "/permissions", label: "权限", end: false },
  { to: "/defense", label: "防御守卫", end: false },
  { to: "/sandbox", label: "沙箱", end: false },
  { to: "/providers", label: "Provider 与认证", end: false },
  { to: "/sessions", label: "会话与恢复", end: false },
  { to: "/teams", label: "团队协作", end: false },
];

// Single-key → route map for the "g <key>" jump shortcuts. All 26 letters are
// taken by earlier pages, so the newest workbenches use "g ;" (providers),
// "g ," (sessions & recovery) and "g ." (teams & swarm) — the punctuation keys
// next to "l"/"m" on US keyboards; they do not steal an existing letter.
const G_BUFFER_ROUTES: Record<string, string> = {
  d: "/",
  r: "/runs",
  w: "/workspaces",
  a: "/agents",
  c: "/checkpoints",
  b: "/budget",
  p: "/config",
  g: "/reports",
  t: "/trend",
  v: "/diff",
  j: "/gate",
  s: "/schedules",
  n: "/capabilities",
  y: "/skills",
  e: "/plugins",
  i: "/appearance",
  q: "/mcp",
  o: "/personalization",
  l: "/validation",
  k: "/doctor",
  u: "/audit",
  m: "/memory",
  h: "/hooks",
  x: "/permissions",
  f: "/defense",
  z: "/sandbox",
  ";": "/providers",
  ",": "/sessions",
  ".": "/teams",
};

const CONN_LABELS: Record<string, string> = {
  connecting: "连接中…",
  connected: "实时流已连接",
  reconnecting: "重连中…",
  disconnected: "已断开",
  unauthorized: "令牌失效",
};

// Sidebar control to select the project root the whole console operates on
// (design §17.5). Commits on blur / Enter so each keystroke doesn't tear down
// and rebuild the SSE subscription.
function ProjectRootInput(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const setProjectRoot = useWebUi((state) => state.setProjectRoot);
  const pushToast = useWebUi((state) => state.pushToast);
  const [value, setValue] = useState(projectRoot);

  useEffect(() => {
    setValue(projectRoot);
  }, [projectRoot]);

  const commit = (): void => {
    const trimmed = value.trim();
    if (trimmed !== projectRoot) {
      setProjectRoot(trimmed);
      // The switch tears down + rebuilds the SSE subscription; acknowledge it
      // so the user knows the path was accepted (and isn't left guessing).
      pushToast(
        "info",
        trimmed ? `已切换项目根目录：${trimmed}` : "已切换为自动探测项目根目录",
      );
    }
  };

  return (
    <div className="project-root">
      <label htmlFor="project-root-input" className="project-root-label">
        项目根目录
      </label>
      <input
        id="project-root-input"
        type="text"
        value={value}
        placeholder="留空则自动探测"
        autoComplete="off"
        onChange={(event) => setValue(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            commit();
            (event.target as HTMLInputElement).blur();
          }
        }}
      />
    </div>
  );
}

export default function App(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const toasts = useWebUi((state) => state.toasts);
  const dismissToast = useWebUi((state) => state.dismissToast);
  const connectionState = useWebUi((state) => state.connectionState);
  const modalCount = useWebUi((state) => state.modalCount);
  const navigate = useNavigate();
  const gBuffer = useRef<string | null>(null);
  const gBufferTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const unsubscribe = subscribeToStatus(projectRoot);
    return unsubscribe;
  }, [projectRoot]);

  // Global keyboard shortcuts.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
      // An open modal (ConfirmDialog/StartDialog) suppresses all global
      // shortcuts so typing inside the dialog can never navigate the page
      // behind it or toggle the chat panel.
      if (modalCount > 0) return;

      const target = event.target as HTMLElement | null;
      // Don't hijack typing in inputs/textareas/contenteditable.
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }

      // "/" or Cmd/Ctrl+K toggles the chat panel (dispatched to ChatPanel).
      if (
        event.key === "/" ||
        ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k")
      ) {
        event.preventDefault();
        window.dispatchEvent(new CustomEvent("iterate:toggle-chat"));
        return;
      }

      // "g <key>" jump navigation. The first "g" arms the buffer; a second
      // single character consumes it (G_BUFFER_ROUTES includes g→/reports, so
      // "gg" jumps to Reports). Any unmapped second key disarms the buffer so
      // a stray keystroke can't leave the shortcut armed for 800ms.
      if (
        event.key.toLowerCase() === "g" &&
        !event.metaKey &&
        !event.ctrlKey &&
        !event.altKey &&
        gBuffer.current !== "g"
      ) {
        event.preventDefault();
        if (gBufferTimer.current) clearTimeout(gBufferTimer.current);
        gBuffer.current = "g";
        gBufferTimer.current = setTimeout(() => {
          gBuffer.current = null;
        }, 800);
        return;
      }

      if (gBuffer.current === "g" && event.key.length === 1) {
        const key = event.key.toLowerCase();
        if (gBufferTimer.current) clearTimeout(gBufferTimer.current);
        gBuffer.current = null;
        const route = G_BUFFER_ROUTES[key];
        if (route) {
          event.preventDefault();
          navigate(route);
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [navigate, modalCount]);

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="dot" />
          iterate-harness
        </div>
        <ProjectRootInput />
        <nav className="nav">
          {NAV_ITEMS.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end}>
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div className="conn-row" title={CONN_LABELS[connectionState]}>
            <span className={`conn-dot ${connectionState}`} />
            {CONN_LABELS[connectionState]}
          </div>
          <ThemeToggle />
        </div>
      </aside>

      <main className="main">
        <ErrorBoundary>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/runs" element={<Runs />} />
            <Route path="/workspaces" element={<Workspaces />} />
            <Route path="/agents" element={<Agents />} />
            <Route path="/checkpoints" element={<Checkpoints />} />
            <Route path="/budget" element={<BudgetRate />} />
            <Route path="/config" element={<ConfigPage />} />
            <Route path="/reports" element={<Reports />} />
            <Route path="/trend" element={<Trend />} />
            <Route path="/diff" element={<Diff />} />
            <Route path="/gate" element={<Gate />} />
            <Route path="/schedules" element={<Schedules />} />
            <Route path="/capabilities" element={<Capabilities />} />
            <Route path="/skills" element={<Skills />} />
            <Route path="/plugins" element={<Plugins />} />
            <Route path="/appearance" element={<Appearance />} />
            <Route path="/mcp" element={<Mcp />} />
            <Route path="/personalization" element={<Personalization />} />
            <Route path="/validation" element={<Validation />} />
            <Route path="/doctor" element={<Doctor />} />
            <Route path="/audit" element={<Audit />} />
            <Route path="/memory" element={<Memory />} />
            <Route path="/hooks" element={<Hooks />} />
            <Route path="/permissions" element={<Permissions />} />
            <Route path="/defense" element={<Defense />} />
            <Route path="/sandbox" element={<Sandbox />} />
            <Route path="/providers" element={<Providers />} />
            <Route path="/sessions" element={<Sessions />} />
            <Route path="/teams" element={<Teams />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </ErrorBoundary>
      </main>

      {/* Announce new toasts to assistive technology; each toast also carries
          role="status" so the live region is announced on insert. */}
      <div className="toasts" aria-live="polite">
        {toasts.map((toast) => (
          <div
            key={toast.id}
            className={`toast ${toast.kind}`}
            onClick={() => dismissToast(toast.id)}
            role="status"
          >
            {toast.message}
          </div>
        ))}
      </div>

      {/* Human-in-the-loop chat panel (design §18): fixed overlay available
          on every page; the harness center is the run, chat is a side panel.
          Wrapped in an ErrorBoundary like every routed page so a chat render
          crash can never blank the whole console. */}
      <ErrorBoundary>
        <ChatPanel />
      </ErrorBoundary>
    </div>
  );
}
