import { observeServerDate } from "../utils/serverClock.ts";
import type {
  AuctioneerDashboard,
  AuditChain,
  Bid,
  BidderBidsAndWins,
  CatalogItem,
  Lot,
  LotCreatePayload,
  MyDisputesResponse,
  PublicReceipt,
  RefreshResponse,
  TokenResponse,
  User,
  Wallet,
  WalletTransaction,
} from "../types/api.ts";

function resolveApiBaseUrl(): string {
  const envUrl = (import.meta.env.VITE_API_URL as string | undefined)?.trim();
  if (envUrl) {
    return envUrl.replace(/\/+$/, "");
  }
  if (typeof window !== "undefined") {
    const isLocalhost = window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1";
    if (!isLocalhost) {
      return "https://leilao-verzel.onrender.com";
    }
  }
  return "";
}

const RAW_API_URL = resolveApiBaseUrl();
const API_BASE = `${RAW_API_URL}/api/v1`;
const TOKEN_STORAGE_KEY = "verzel_token";
// E-8: o refresh token (opaco, 7 dias) vive ao lado do access token. Ele é
// a única coisa que renova a sessão sem pedir a senha de novo — e é
// revogável no servidor (logout, troca de senha, reuso detectado).
const REFRESH_TOKEN_STORAGE_KEY = "verzel_refresh_token";

export function getStoredToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Armazenamento indisponível: o token vale só nesta sessão.
  }
}

export function getStoredRefreshToken(): string | null {
  try {
    return localStorage.getItem(REFRESH_TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredRefreshToken(token: string | null): void {
  try {
    if (token) {
      localStorage.setItem(REFRESH_TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(REFRESH_TOKEN_STORAGE_KEY);
    }
  } catch {
    // Armazenamento indisponível: o refresh vale só nesta sessão.
  }
}

function newIdempotencyKey(): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  // Fallback para ambientes sem crypto.randomUUID.
  return `idemp-${Date.now()}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
}

// E-8: renovação do access token (30 min) com o refresh token.
//
// Várias chamadas podem receber 401 ao mesmo tempo (ex.: o lote e a
// carteira atualizando juntos): um único refresh em voo serve a todas —
// sem isso, cada uma rotacionaria o token e as demais veriam "reuso" e
// teriam a sessão revogada.
let refreshPromise: Promise<boolean> | null = null;

async function tryRefreshAccessToken(): Promise<boolean> {
  if (refreshPromise) {
    return refreshPromise;
  }
  refreshPromise = (async () => {
    const refreshToken = getStoredRefreshToken();
    if (!refreshToken) {
      return false;
    }
    try {
      const res = await authApi.refresh(refreshToken);
      setStoredToken(res.access_token);
      setStoredRefreshToken(res.refresh_token);
      return true;
    } catch {
      // Refresh inválido, expirado ou reutilizado: a sessão morreu no
      // servidor. Limpa os dois tokens para não repetir a tentativa.
      setStoredToken(null);
      setStoredRefreshToken(null);
      return false;
    } finally {
      refreshPromise = null;
    }
  })();
  return refreshPromise;
}

function decodeJwtPayload(token: string): { exp?: number } | null {
  try {
    const part = token.split(".")[1];
    if (!part) {
      return null;
    }
    // Só lê o `exp` (sem verificar assinatura — isso é papel do servidor).
    const normalized = part.replace(/-/g, "+").replace(/_/g, "/");
    const padded =
      normalized + "=".repeat((4 - (normalized.length % 4)) % 4);
    const json = atob(padded);
    return JSON.parse(json) as { exp?: number };
  } catch {
    return null;
  }
}

// Garante um access token usável antes de abrir um canal que não se
// renova sozinho (o WebSocket de notificações). Devolve false quando a
// sessão morreu e não há como renovar.
export async function ensureFreshAccessToken(): Promise<boolean> {
  const token = getStoredToken();
  if (!token) {
    return false;
  }
  const payload = decodeJwtPayload(token);
  const expiresAtMs = payload?.exp ? payload.exp * 1000 : 0;
  if (!expiresAtMs || expiresAtMs - Date.now() > 60_000) {
    return true;
  }
  return tryRefreshAccessToken();
}

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  maxRetries: number = 2,
): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };

  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  // Idempotência (F-6): toda escrita leva uma chave única por operação, a
  // mesma em todas as tentativas desta chamada. O backend honra a chave em
  // lance e depósito: a mesma chave com o mesmo conteúdo devolve a resposta
  // original em vez de executar de novo; com outro conteúdo, 409.
  const method = (options.method ?? "GET").toUpperCase();
  const isReadOnly = method === "GET" || method === "HEAD";
  if (!isReadOnly) {
    headers["Idempotency-Key"] = newIdempotencyKey();
  }

  // Retentativas só para leituras (F-6): retentar um POST após erro de rede
  // ou 502/503/504 podia registrar o lance/depósito duas vezes, porque não
  // há como saber se o servidor já processou a primeira tentativa.
  const shouldRetry = (attempt: number): boolean =>
    isReadOnly && attempt < maxRetries;

  // E-8: o access token dura 30 minutos. Um 401 por expiração tenta a
  // renovação uma única vez por chamada e refaz a requisição com o token
  // novo — inclusive POSTs, que foram rejeitados antes de executar.
  let refreshedOnce = false;

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    let response: Response;
    try {
      response = await fetch(`${API_BASE}${path}`, {
        ...options,
        headers,
      });
      // Calibra o relógio do servidor com o `Date` da primeira resposta (F-4).
      observeServerDate(response.headers.get("Date"));
    } catch (networkErr) {
      if (shouldRetry(attempt)) {
        await new Promise((resolve) => setTimeout(resolve, 600 * (attempt + 1)));
        continue;
      }
      throw networkErr;
    }

    if (
      (response.status === 502 || response.status === 503 || response.status === 504) &&
      shouldRetry(attempt)
    ) {
      await new Promise((resolve) => setTimeout(resolve, 700 * (attempt + 1)));
      continue;
    }

    if (
      response.status === 401 &&
      !refreshedOnce &&
      path !== "/auth/refresh"
    ) {
      refreshedOnce = true;
      const renewed = await tryRefreshAccessToken();
      if (renewed) {
        const freshToken = getStoredToken();
        if (freshToken) {
          headers.Authorization = `Bearer ${freshToken}`;
        }
        continue;
      }
      // Sem refresh válido, a sessão morreu: cai no erro 401 abaixo.
    }

    if (!response.ok) {
      let errorDetail = `Erro HTTP ${response.status}`;
      try {
        const errBody = await response.json();
        if (typeof errBody?.detail === "string") {
          errorDetail = errBody.detail;
        } else if (Array.isArray(errBody?.detail)) {
          errorDetail = errBody.detail.map((d: { msg?: string }) => d.msg).join("; ");
        }
      } catch {
        // Corpo de erro fora do formato esperado: mantém a mensagem padrão.
      }
      throw new Error(errorDetail);
    }

    return (await response.json()) as T;
  }

  throw new Error("Serviço temporariamente indisponível.");
}

export const authApi = {
  login(email: string, password: string): Promise<TokenResponse> {
    return apiRequest<TokenResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
  },

  register(
    name: string,
    email: string,
    password: string,
  ): Promise<TokenResponse> {
    return apiRequest<TokenResponse>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ name, email, password }),
    });
  },

  me(): Promise<User> {
    return apiRequest<User>("/auth/me");
  },

  // E-8: troca o refresh token por um par novo (o servidor rotaciona: o
  // token enviado não vale mais). Não passa pelo retry de 401 do
  // `apiRequest` — um refresh inválido é erro final, não expiração.
  refresh(refreshToken: string): Promise<RefreshResponse> {
    return apiRequest<RefreshResponse>("/auth/refresh", {
      method: "POST",
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
  },

  logout(refreshToken: string): Promise<{ detail: string }> {
    return apiRequest<{ detail: string }>("/auth/logout", {
      method: "POST",
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
  },

  // E-8: a troca de senha revoga a sessão antiga no servidor (access +
  // refresh). A resposta traz um par novo — quem chama precisa guardá-lo
  // (ver `AuthContext.changePassword`).
  changePassword(
    currentPassword: string,
    newPassword: string,
  ): Promise<TokenResponse> {
    return apiRequest<TokenResponse>("/auth/change-password", {
      method: "POST",
      body: JSON.stringify({
        current_password: currentPassword,
        new_password: newPassword,
      }),
    });
  },
};

export const walletApi = {
  getMe(): Promise<Wallet> {
    return apiRequest<Wallet>("/wallets/me");
  },

  deposit(amountCents: number): Promise<Wallet> {
    return apiRequest<Wallet>("/wallets/deposit", {
      method: "POST",
      body: JSON.stringify({ amount_cents: amountCents }),
    });
  },

  listTransactions(): Promise<WalletTransaction[]> {
    return apiRequest<WalletTransaction[]>("/wallets/transactions");
  },
};

export const catalogApi = {
  search(query?: string, skip: number = 0, limit: number = 8): Promise<CatalogItem[]> {
    const params = new URLSearchParams();
    if (query?.trim()) {
      params.set("q", query.trim());
    }
    if (skip > 0) {
      params.set("skip", String(skip));
    }
    if (limit > 0) {
      params.set("limit", String(limit));
    }
    const qs = params.toString() ? `?${params.toString()}` : "";
    return apiRequest<CatalogItem[]>(`/catalog${qs}`, {}, 3);
  },
};

export const lotsApi = {
  listPublic(statusFilter?: string, queryText?: string): Promise<Lot[]> {
    const params = new URLSearchParams();
    if (statusFilter && statusFilter !== "ALL") {
      params.set("status", statusFilter);
    }
    if (queryText && queryText.trim()) {
      params.set("q", queryText.trim());
    }
    const qs = params.toString() ? `?${params.toString()}` : "";
    return apiRequest<Lot[]>(`/lots${qs}`);
  },

  getById(lotId: string): Promise<Lot> {
    return apiRequest<Lot>(`/lots/${lotId}`);
  },

  create(payload: LotCreatePayload): Promise<Lot> {
    return apiRequest<Lot>("/lots", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  cancel(lotId: string): Promise<Lot> {
    return apiRequest<Lot>(`/lots/${lotId}/cancel`, {
      method: "POST",
    });
  },

  placeBid(lotId: string, amountCents: number): Promise<Bid> {
    return apiRequest<Bid>(`/lots/${lotId}/bids`, {
      method: "POST",
      body: JSON.stringify({ amount_cents: amountCents }),
    });
  },

  getAuditChain(lotId: string): Promise<AuditChain> {
    return apiRequest<AuditChain>(`/lots/${lotId}/audit`);
  },

  getMyDisputes(): Promise<MyDisputesResponse> {
    return apiRequest<MyDisputesResponse>("/lots/my-disputes");
  },
};

export const settlementApi = {
  getPublicReceipt(receiptCode: string): Promise<PublicReceipt> {
    return apiRequest<PublicReceipt>(`/receipts/${encodeURIComponent(receiptCode)}`);
  },

  getMyBidsAndWins(): Promise<BidderBidsAndWins> {
    return apiRequest<BidderBidsAndWins>("/me/bids-and-wins");
  },

  getAuctioneerDashboard(): Promise<AuctioneerDashboard> {
    return apiRequest<AuctioneerDashboard>("/auctioneer/dashboard");
  },
};
