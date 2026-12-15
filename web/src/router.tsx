import { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Outlet,
  redirect,
} from "@tanstack/react-router";
import { ActivityPage } from "@/routes/activity";
import { AssistantPage } from "@/routes/assistant";
import { SecurityPage } from "@/routes/security";
import { LoginPage, SetupPage } from "@/routes/auth-pages";
import { ChatPage } from "@/routes/chat";
import { AutomationsPage } from "@/routes/automations";
import { GoalsPage } from "@/routes/goals";
import { IntegrationsPage, type IntegrationsSearch } from "@/routes/integrations";
import { WorkflowRunPage } from "@/routes/workflow-run";
import { FeedsPage } from "@/routes/feeds";
import { McpPage } from "@/routes/mcp";
import { FollowupsPage } from "@/routes/followups";
import { MemoryPage } from "@/routes/memory";
import { NotificationsPage } from "@/routes/notifications";
import { TodayPage } from "@/routes/today";
import { CompanionProvider } from "@/features/companion/companion-provider";
import { api } from "@/lib/api";

interface RouterContext {
  queryClient: QueryClient;
}

function RootLayout() {
  // One account stream for the whole session: it survives page changes.
  return (
    <CompanionProvider>
      <Outlet />
    </CompanionProvider>
  );
}

const rootRoute = createRootRouteWithContext<RouterContext>()({ component: RootLayout });

async function setupRequired(qc: QueryClient): Promise<boolean> {
  const status = await qc.ensureQueryData({ queryKey: ["setup-status"], queryFn: api.setupStatus });
  return status.setup_required;
}

async function requireUser({ context }: { context: RouterContext }): Promise<void> {
  if (await setupRequired(context.queryClient)) throw redirect({ to: "/setup" });
  const me = await context.queryClient.ensureQueryData({ queryKey: ["me"], queryFn: api.me });
  if (!me) throw redirect({ to: "/login" });
}

const indexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/",
  beforeLoad: requireUser,
  component: TodayPage,
});

const chatRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/chat",
  validateSearch: (search: Record<string, unknown>): { c?: string } =>
    typeof search.c === "string" && /^[0-9a-f-]{36}$/i.test(search.c) ? { c: search.c } : {},
  beforeLoad: async ({ context }) => {
    await requireUser({ context });
    const profile = await context.queryClient.ensureQueryData({
      queryKey: ["profile"],
      queryFn: api.profile,
    });
    if (!profile.onboarding_completed) throw redirect({ to: "/assistant" });
  },
  component: function ChatRouteComponent() {
    const { c } = chatRoute.useSearch();
    return <ChatPage conversationId={c} />;
  },
});

const assistantRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/assistant",
  beforeLoad: requireUser,
  component: AssistantPage,
});

const securityRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/security",
  beforeLoad: requireUser,
  component: SecurityPage,
});

const activityRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/activity",
  beforeLoad: requireUser,
  component: ActivityPage,
});

const memoryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/memory",
  beforeLoad: requireUser,
  component: MemoryPage,
});

const goalsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/goals",
  beforeLoad: requireUser,
  component: GoalsPage,
});

const automationsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/automations",
  beforeLoad: requireUser,
  component: AutomationsPage,
});

const OAUTH_ERRORS = new Set([
  "state_invalid",
  "denied",
  "provider_error",
  "exchange_failed",
  "scope_missing",
  "no_refresh_token",
  "session",
  "not_configured",
]);

const integrationsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/integrations",
  validateSearch: (search: Record<string, unknown>): IntegrationsSearch => ({
    ...(search.connected === "google" ? { connected: "google" as const } : {}),
    ...(typeof search.error === "string" && OAUTH_ERRORS.has(search.error)
      ? { error: search.error }
      : {}),
  }),
  beforeLoad: requireUser,
  component: function IntegrationsRouteComponent() {
    const search = integrationsRoute.useSearch();
    return <IntegrationsPage {...search} />;
  },
});

const workflowRunRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/workflows/$id",
  beforeLoad: requireUser,
  component: function WorkflowRunRouteComponent() {
    const { id } = workflowRunRoute.useParams();
    return <WorkflowRunPage id={id} />;
  },
});

const followupsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/followups",
  beforeLoad: requireUser,
  component: FollowupsPage,
});

const feedsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/feeds",
  beforeLoad: requireUser,
  component: FeedsPage,
});

const mcpRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/mcp",
  beforeLoad: requireUser,
  component: McpPage,
});

const notificationsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/notifications",
  beforeLoad: requireUser,
  component: NotificationsPage,
});

const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/login",
  beforeLoad: async ({ context }) => {
    if (await setupRequired(context.queryClient)) throw redirect({ to: "/setup" });
  },
  component: LoginPage,
});

const setupRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/setup",
  beforeLoad: async ({ context }) => {
    if (!(await setupRequired(context.queryClient))) throw redirect({ to: "/login" });
  },
  component: SetupPage,
});

export function buildRouter(queryClient: QueryClient) {
  return createRouter({
    routeTree: rootRoute.addChildren([
      indexRoute,
      chatRoute,
      assistantRoute,
      securityRoute,
      memoryRoute,
      goalsRoute,
      automationsRoute,
      notificationsRoute,
      integrationsRoute,
      workflowRunRoute,
      followupsRoute,
      feedsRoute,
      mcpRoute,
      activityRoute,
      loginRoute,
      setupRoute,
    ]),
    context: { queryClient },
    defaultPendingComponent: () => null,
  });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof buildRouter>;
  }
}
