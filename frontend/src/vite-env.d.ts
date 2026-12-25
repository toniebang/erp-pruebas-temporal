/// <reference types="vite/client" />

interface ImportMetaEnv {
  /**
   * Dominio base de los subdominios de empresa (`<empresa>.<dominio base>`), el mismo que
   * `TENANT_BASE_DOMAIN` del backend. En desarrollo, `localhost`.
   */
  readonly VITE_TENANT_BASE_DOMAIN?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
