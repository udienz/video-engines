import createClient from "openapi-fetch";
import type { paths } from "./schema";

// The API owns the session cookie. Browser code never receives an access token.
export const api = createClient<paths>({ baseUrl: "/api", credentials: "same-origin" });
