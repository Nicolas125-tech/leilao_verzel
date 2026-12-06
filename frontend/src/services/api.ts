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
