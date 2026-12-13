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
import { LoginPage, SetupPage } from "@/routes/auth-pages";
import { ChatPage } from "@/routes/chat";
import { MemoryPage } from "@/routes/memory";
import { TodayPage } from "@/routes/today";
import { api } from "@/lib/api";

interface RouterContext {
  queryClient: QueryClient;
}

const rootRoute = createRootRouteWithContext<RouterContext>()({ component: Outlet });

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
      memoryRoute,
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
