import selected from "virtual:specspace-product-lens";
import type { ProductProjection } from "./model/projection";

// The Vite loader owns decoding. A runtime re-export here would initialize
// the Zod schema and retain the pilot's literal pins in the application.
export type { ProductProjection, ProductActivation } from "./model/projection";
export { sampleProjection, measuredProjection } from "./model/fixtures";

export const pilotRequested = selected !== null;
export const pilotProjection: ProductProjection | null = selected || null;
