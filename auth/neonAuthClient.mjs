import { createAuthClient } from "@neon/auth";
import { BetterAuthVanillaAdapter } from "@neon/auth/vanilla/adapters";

function buildNodeFetchOptions(origin) {
  const cookies = new Map();

  const serializeCookies = () =>
    Array.from(cookies.entries())
      .map(([k, v]) => `${k}=${v}`)
      .join("; ");

  const captureSetCookies = (response) => {
    if (!response?.headers) return;
    const setCookies =
      typeof response.headers.getSetCookie === "function"
        ? response.headers.getSetCookie()
        : [];
    for (const raw of setCookies) {
      const [nameValue] = raw.split(";");
      const eqIdx = nameValue.indexOf("=");
      if (eqIdx > 0) {
        const name = nameValue.slice(0, eqIdx).trim();
        const value = nameValue.slice(eqIdx + 1).trim();
        if (value === "") {
          cookies.delete(name);
        } else {
          cookies.set(name, value);
        }
      }
    }
  };

  return {
    headers: {
      Origin: origin,
    },
    onRequest: (context) => {
      if (cookies.size === 0) return;
      const cookieHeader = serializeCookies();
      if (context.headers instanceof Headers) {
        if (!context.headers.has("cookie")) {
          context.headers.set("cookie", cookieHeader);
        }
      } else {
        context.headers = {
          ...(context.headers || {}),
          cookie: cookieHeader,
        };
      }
    },
    onSuccess: (context) => {
      captureSetCookies(context?.response);
    },
    onResponse: (context) => {
      captureSetCookies(context?.response);
    },
  };
}

/**
 * Create a Neon Managed Better Auth client using @neon/auth.
 */
export function createNeonAuthClient({
  baseUrl = process.env.NEON_AUTH_BASE_URL,
  origin = process.env.NEON_AUTH_ORIGIN || "http://localhost:8000",
} = {}) {
  if (!baseUrl) {
    throw new Error("NEON_AUTH_BASE_URL is required");
  }

  if (typeof window !== "undefined") {
    return createAuthClient(baseUrl);
  }

  return createAuthClient(baseUrl, {
    adapter: BetterAuthVanillaAdapter({
      fetchOptions: buildNodeFetchOptions(origin),
    }),
  });
}

/**
 * Sign up a new user with email and password via Neon Managed Better Auth.
 */
export async function signUpWithEmail(auth, { email, password, name }) {
  const { data, error } = await auth.signUp.email({
    email,
    password,
    name,
  });
  if (error) {
    throw new Error(error.message || `Sign-up failed (${error.status || "unknown"})`);
  }
  return data;
}

/**
 * Read the currently authenticated user from Neon Auth session state.
 */
export async function getCurrentUser(auth) {
  const { data, error } = await auth.getSession({
    query: { disableCookieCache: true },
  });
  if (error) {
    throw new Error(error.message || `getSession failed (${error.status || "unknown"})`);
  }
  return data?.user ?? null;
}
