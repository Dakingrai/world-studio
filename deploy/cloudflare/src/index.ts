import { Container, getContainer } from "@cloudflare/containers";

export interface Env {
  ASSETS: Fetcher;
  WORLD_STUDIO_CONTAINER: DurableObjectNamespace<WorldStudioContainer>;
}

/**
 * Single persistent World Studio backend container (FastAPI + NumPy + SQLite).
 * Scales to zero after 15 minutes of inactivity to stay within the $5/mo Workers Paid base.
 */
export class WorldStudioContainer extends Container {
  defaultPort = 8080;
  sleepAfter = "15m";
  envVars = {
    WORLD_STUDIO_DB_PATH: "/data/world_studio.sqlite",
    PORT: "8080",
  };

  override onStart(): void {
    console.log(JSON.stringify({ event: "container_start", service: "world-studio" }));
  }

  override onStop(): void {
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

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    // Proxy all World Studio API calls to the singleton backend container
    if (url.pathname.startsWith("/api/") || url.pathname === "/api") {
      const container = getContainer(env.WORLD_STUDIO_CONTAINER, "primary");
      return container.fetch(request);
    }

    // Serve the static 3D World + Studio SPA directly from Cloudflare's edge CDN
    return env.ASSETS.fetch(request);
  },
};
