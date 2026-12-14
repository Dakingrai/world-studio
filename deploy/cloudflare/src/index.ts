import { Container, getContainer } from "@cloudflare/containers";
import { verifyCloudflareAccessRequest } from "./accessAuth";

export interface Env {
  ASSETS: Fetcher;
  WORLD_DATA: R2Bucket;
  WORLD_STUDIO_CONTAINER: DurableObjectNamespace<WorldStudioContainer>;
  CF_ACCESS_TEAM_DOMAIN?: string;
  CF_ACCESS_AUD?: string;
  WORLD_STUDIO_LLM_API_KEY?: string;
  WORLD_STUDIO_LLM_BASE_URL?: string;
  WORLD_STUDIO_LLM_MODEL?: string;
}

const R2_DB_KEY = "world_studio.sqlite";
const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

/**
 * Single persistent World Studio backend container (FastAPI + NumPy + SQLite) backed by Cloudflare R2.
 * Scales to zero after 15 minutes of inactivity; automatically restores SQLite from R2 on wake and
 * persists backups to R2 after mutating API calls and before sleep.
 */
export class WorldStudioContainer extends Container<Env> {
  defaultPort = 8080;
  sleepAfter = "15m";
  envVars: Record<string, string> = {
    WORLD_STUDIO_DB_PATH: "/data/world_studio.sqlite",
    PORT: "8080",
  };

  constructor(ctx: ConstructorParameters<typeof Container<Env>>[0], env: Env) {
    super(ctx, env);
    if (env.WORLD_STUDIO_LLM_API_KEY) {
      this.envVars.WORLD_STUDIO_LLM_API_KEY = env.WORLD_STUDIO_LLM_API_KEY;
    }
    if (env.WORLD_STUDIO_LLM_BASE_URL) {
      this.envVars.WORLD_STUDIO_LLM_BASE_URL = env.WORLD_STUDIO_LLM_BASE_URL;
    }
    if (env.WORLD_STUDIO_LLM_MODEL) {
      this.envVars.WORLD_STUDIO_LLM_MODEL = env.WORLD_STUDIO_LLM_MODEL;
    }
  }

  private hydrated = false;
  private dirty = false;
  private hydratePromise: Promise<void> | null = null;
  private persistInFlight = false;

  private async computeEnvHash(): Promise<string> {
    const entries = Object.entries(this.envVars).sort(([a], [b]) => a.localeCompare(b));
    const buf = await crypto.subtle.digest(
      "SHA-256",
      new TextEncoder().encode(JSON.stringify(entries)),
    );
    return Array.from(new Uint8Array(buf))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  }

  private async ensureHydrated(): Promise<void> {
    if (this.hydrated) return;
    if (!this.hydratePromise) {
      this.hydratePromise = (async () => {
        try {
          const nextEnvHash = await this.computeEnvHash();
          const prevEnvHash = await this.ctx.storage.get<string>("container_env_hash");
          if (prevEnvHash !== nextEnvHash) {
            try {
              await this.destroy();
            } catch {
              // Ignore if container was not running yet
            }
            await this.ctx.storage.put("container_env_hash", nextEnvHash);
          }
          await this.startAndWaitForPorts();
          const obj = await this.env.WORLD_DATA.get(R2_DB_KEY);
          if (obj) {
            const bytes = await obj.arrayBuffer();
            const res = await this.containerFetch(
              new Request("http://container/_internal/db", {
                method: "PUT",
                body: bytes,
                headers: { "content-type": "application/octet-stream" },
              }),
            );
            if (!res.ok) {
              throw new Error(`_internal/db PUT returned ${res.status}`);
            }
            console.log(
              JSON.stringify({
                event: "r2_hydrate",
                status: res.status,
                bytes: bytes.byteLength,
              }),
            );
          } else {
            console.log(JSON.stringify({ event: "r2_hydrate_empty" }));
          }
          this.hydrated = true;
        } catch (err) {
          console.error(
            JSON.stringify({
              event: "r2_hydrate_error",
              message: err instanceof Error ? err.message : String(err),
            }),
          );
        } finally {
          this.hydratePromise = null;
        }
      })();
    }
    await this.hydratePromise;
  }

  private async persistToR2(): Promise<void> {
    if (this.persistInFlight || !this.hydrated || !this.dirty) return;
    this.persistInFlight = true;
    try {
      const res = await this.containerFetch(new Request("http://container/_internal/db"));
      if (res.ok) {
        const bytes = await res.arrayBuffer();
        if (bytes.byteLength > 0) {
          await this.env.WORLD_DATA.put(R2_DB_KEY, bytes, {
            httpMetadata: { contentType: "application/octet-stream" },
          });
          this.dirty = false;
          console.log(JSON.stringify({ event: "r2_persist", bytes: bytes.byteLength }));
        }
      }
    } catch (err) {
      console.error(
        JSON.stringify({
          event: "r2_persist_error",
          message: err instanceof Error ? err.message : String(err),
        }),
      );
    } finally {
      this.persistInFlight = false;
    }
  }

  override async fetch(request: Request): Promise<Response> {
    await this.ensureHydrated();
    const res = await super.fetch(request);
    const url = new URL(request.url);
    const isReadOnlyAssistantInterpret = url.pathname.endsWith("/assistant/interpret");
    if (
      MUTATING_METHODS.has(request.method.toUpperCase()) &&
      !isReadOnlyAssistantInterpret &&
      res.ok
    ) {
      this.dirty = true;
      this.ctx.waitUntil(this.persistToR2());
    }
    return res;
  }

  override onStart(): void {
    console.log(JSON.stringify({ event: "container_start", service: "world-studio" }));
  }

  override async onStop(): Promise<void> {
    if (this.dirty) {
      await this.persistToR2();
    }
    this.hydrated = false;
    this.dirty = false;
    console.log(JSON.stringify({ event: "container_stop", service: "world-studio" }));
  }

  override onError(error: unknown): void {
    console.error(
      JSON.stringify({
        event: "container_error",
        service: "world-studio",
        message: error instanceof Error ? error.message : String(error),
      }),
    );
  }
}

function requiresAuthorAuth(method: string, pathname: string): boolean {
  if (MUTATING_METHODS.has(method.toUpperCase())) {
    return true;
  }
  if (pathname.startsWith("/api/assistant") || pathname.includes("/assistant/")) {
    return true;
  }
  return false;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    // Block external access to internal container DB sync routes
    if (url.pathname.startsWith("/_internal/")) {
      return new Response("Not Found", { status: 404 });
    }

    const accessConfigured = Boolean(env.CF_ACCESS_TEAM_DOMAIN && env.CF_ACCESS_AUD);

    // Cloudflare Access protects /auth/login at the edge and sets the CF_Authorization cookie.
    // Once authenticated, redirect straight back into World Studio.
    if (url.pathname === "/auth/login") {
      const target = new URL("/?studio=1", url.origin);
      return Response.redirect(target.toString(), 302);
    }

    // Lightweight auth status endpoint for the Studio UI
    if (url.pathname === "/api/auth/me") {
      if (!accessConfigured) {
        return Response.json({
          auth_enabled: false,
          authenticated: true,
          email: null,
          login_url: null,
          logout_url: null,
        });
      }
      const identity = await verifyCloudflareAccessRequest(
        request,
        env.CF_ACCESS_TEAM_DOMAIN!,
        env.CF_ACCESS_AUD!,
      );
      return Response.json({
        auth_enabled: true,
        authenticated: identity !== null,
        email: identity?.email ?? null,
        login_url: "/auth/login",
        logout_url: "/cdn-cgi/access/logout",
      });
    }

    // Proxy World Studio API calls to the singleton R2-backed backend container,
    // gating all mutations and AI assistant endpoints behind verified Cloudflare Access JWTs.
    if (url.pathname.startsWith("/api/") || url.pathname === "/api") {
      if (accessConfigured && requiresAuthorAuth(request.method, url.pathname)) {
        const identity = await verifyCloudflareAccessRequest(
          request,
          env.CF_ACCESS_TEAM_DOMAIN!,
          env.CF_ACCESS_AUD!,
        );
        if (!identity) {
          return Response.json(
            {
              error: "Unauthorized",
              detail: "Sign in with Cloudflare Access to edit this world or use AI authoring.",
              login_url: "/auth/login",
            },
            { status: 401 },
          );
        }
      }
      const container = getContainer(env.WORLD_STUDIO_CONTAINER, "primary");
      return container.fetch(request);
    }

    // Serve the static 3D World + Studio SPA directly from Cloudflare's edge CDN
    return env.ASSETS.fetch(request);
  },
};
