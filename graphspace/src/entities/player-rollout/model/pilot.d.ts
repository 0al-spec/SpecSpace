interface ImportMetaEnv {
  readonly SPECSPACE_PILOT_DEV: boolean;
}

declare module "virtual:specspace-product-lens" {
  const selected: import("./projection").ProductProjection | false | null;
  export default selected;
}
