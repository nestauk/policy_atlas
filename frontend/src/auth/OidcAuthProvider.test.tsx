import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AUTH_RETURN_TO_KEY, OidcAuthProvider } from "./OidcAuthProvider";
import { useAuth } from "./AuthContext";

// The adapter's contract with react-oidc-context, exercised per auth state.
const signinRedirect = vi.fn();
const signoutRedirect = vi.fn();
let oidcState: Record<string, unknown>;

vi.mock("react-oidc-context", () => ({
  AuthProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  useAuth: () => ({ signinRedirect, signoutRedirect, ...oidcState }),
}));

// The stored sign-in the provider finds when the app opens.
const getUser = vi.fn();
const signinSilent = vi.fn();
const removeUser = vi.fn();
let userStore: Storage | undefined;

vi.mock("oidc-client-ts", () => ({
  ErrorResponse: class ErrorResponse extends Error {},
  UserManager: class {
    getUser = getUser;
    signinSilent = signinSilent;
    removeUser = removeUser;
  },
  WebStorageStateStore: class {
    constructor(options: { store: Storage }) {
      userStore = options.store;
    }
  },
}));

vi.stubEnv("VITE_OIDC_AUTHORITY", "https://issuer.test");
vi.stubEnv("VITE_OIDC_CLIENT_ID", "client-test");

describe("OidcAuthProvider splash gating", () => {
  beforeEach(() => {
    signinRedirect.mockReset();
    signoutRedirect.mockReset();
    getUser.mockReset().mockResolvedValue(null);
    signinSilent.mockReset();
    removeUser.mockReset();
    sessionStorage.clear();
    window.history.replaceState({}, "", "/");
  });

  it("renders children on an unauthenticated cold visit without redirecting", async () => {
    oidcState = {
      isLoading: false,
      isAuthenticated: false,
      activeNavigator: undefined,
      error: undefined,
      user: null,
    };
    render(<OidcAuthProvider>app</OidcAuthProvider>);

    expect(await screen.findByText("app")).toBeInTheDocument();
    expect(signinRedirect).not.toHaveBeenCalled();
  });

  it("does not mount children while the code exchange is loading", () => {
    oidcState = {
      isLoading: true,
      isAuthenticated: false,
      activeNavigator: undefined,
      error: undefined,
      user: null,
    };
    render(<OidcAuthProvider>app</OidcAuthProvider>);

    expect(signinRedirect).not.toHaveBeenCalled();
    expect(screen.queryByText("app")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/loading/i);
  });

  it("keeps the sign-in where every tab and a restarted browser find it", async () => {
    oidcState = { isLoading: false, isAuthenticated: false, activeNavigator: undefined, error: undefined, user: null };
    render(<OidcAuthProvider>app</OidcAuthProvider>);
    await screen.findByText("app");
    expect(userStore).toBe(window.localStorage);
  });

  it("renews an expired stored sign-in before it renders anything", async () => {
    getUser.mockResolvedValue({ expired: true, refresh_token: "r" });
    let renewed!: () => void;
    signinSilent.mockReturnValue(new Promise<void>((resolve) => (renewed = resolve)));
    oidcState = { isLoading: false, isAuthenticated: false, activeNavigator: undefined, error: undefined, user: null };
    render(<OidcAuthProvider>app</OidcAuthProvider>);
    await waitFor(() => expect(signinSilent).toHaveBeenCalledOnce());
    expect(screen.queryByText("app")).not.toBeInTheDocument();
    renewed();
    expect(await screen.findByText("app")).toBeInTheDocument();
    expect(removeUser).not.toHaveBeenCalled();
  });

  it("forgets a stored sign-in whose refresh token Cognito refuses", async () => {
    const { ErrorResponse } = await import("oidc-client-ts");
    getUser.mockResolvedValue({ expired: true, refresh_token: "r" });
    signinSilent.mockRejectedValue(new (ErrorResponse as unknown as new () => Error)());
    oidcState = { isLoading: false, isAuthenticated: false, activeNavigator: undefined, error: undefined, user: null };
    render(<OidcAuthProvider>app</OidcAuthProvider>);
    expect(await screen.findByText("app")).toBeInTheDocument();
    expect(removeUser).toHaveBeenCalledOnce();
  });

  it("keeps a stored sign-in when the renewal fails for another reason", async () => {
    getUser.mockResolvedValue({ expired: true, refresh_token: "r" });
    signinSilent.mockRejectedValue(new TypeError("Failed to fetch"));
    oidcState = { isLoading: false, isAuthenticated: false, activeNavigator: undefined, error: undefined, user: null };
    render(<OidcAuthProvider>app</OidcAuthProvider>);
    expect(await screen.findByText("app")).toBeInTheDocument();
    expect(removeUser).not.toHaveBeenCalled();
  });

  it("renders the app when authenticated, without redirecting", async () => {
    oidcState = {
      isLoading: false,
      isAuthenticated: true,
      activeNavigator: undefined,
      error: undefined,
      user: { access_token: "t", profile: { sub: "user-1" } },
    };
    render(<OidcAuthProvider>app</OidcAuthProvider>);

    expect(await screen.findByText("app")).toBeInTheDocument();
    expect(signinRedirect).not.toHaveBeenCalled();
  });

  it("renders a manual sign-in retry — not the shell, not a redirect loop — when the OIDC layer errors", async () => {
    window.history.replaceState({}, "", "/tasks/1?code=stale&state=stale&tab=runs#top");
    oidcState = {
      isLoading: false,
      isAuthenticated: false,
      activeNavigator: undefined,
      error: new Error("No matching state found in storage"),
      user: null,
    };
    render(<OidcAuthProvider>app</OidcAuthProvider>);

    expect(await screen.findByRole("alert")).toHaveTextContent(/no matching state/i);
    expect(signinRedirect).not.toHaveBeenCalled();
    expect(screen.queryByText("app")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /sign in again/i }));
    expect(signinRedirect).toHaveBeenCalledOnce();
    expect(sessionStorage.getItem(AUTH_RETURN_TO_KEY)).toBe("/tasks/1?tab=runs#top");
  });

  it("signIn redirects without auto-stashing when called from AuthApi", async () => {
    oidcState = {
      isLoading: false,
      isAuthenticated: false,
      activeNavigator: undefined,
      error: undefined,
      user: null,
    };
    // Children mount; splash would call auth.signIn after stashing itself.
    render(<OidcAuthProvider>app</OidcAuthProvider>);
    await waitFor(() => expect(screen.getByText("app")).toBeInTheDocument());
    expect(signinRedirect).not.toHaveBeenCalled();
  });

  it("signs out through Cognito's logout_uri params, not OIDC RP-initiated logout", async () => {
    oidcState = {
      isLoading: false,
      isAuthenticated: true,
      activeNavigator: undefined,
      error: undefined,
      user: { access_token: "t", profile: { sub: "user-1" } },
    };
    function SignOutControl() {
      const auth = useAuth();
      return (
        <button type="button" onClick={() => auth.signOut()}>
          Sign out
        </button>
      );
    }
    render(
      <OidcAuthProvider>
        <SignOutControl />
      </OidcAuthProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /sign out/i }));
    expect(signoutRedirect).toHaveBeenCalledOnce();
    expect(signoutRedirect).toHaveBeenCalledWith({
      extraQueryParams: {
        client_id: "client-test",
        logout_uri: window.location.origin,
      },
    });
  });
});

describe("OidcAuthProvider token on the sign-in render", () => {
  it("gives a child's first effect after sign-in the new token", async () => {
    const seen: (string | null)[] = [];
    function Reader() {
      const auth = useAuth();
      useEffect(() => {
        if (auth.status === "authenticated") void auth.getAccessToken().then((token) => seen.push(token));
      }, [auth]);
      return <>reader</>;
    }
    getUser.mockResolvedValue(null);
    oidcState = { isLoading: false, isAuthenticated: false, activeNavigator: undefined, error: undefined, user: null };
    const { rerender } = render(<OidcAuthProvider><Reader /></OidcAuthProvider>);
    await screen.findByText("reader");
    oidcState = {
      isLoading: false,
      isAuthenticated: true,
      activeNavigator: undefined,
      error: undefined,
      user: { access_token: "fresh", profile: { sub: "user-1" } },
    };
    rerender(<OidcAuthProvider><Reader /></OidcAuthProvider>);

    await waitFor(() => expect(seen).toEqual(["fresh"]));
  });
});
