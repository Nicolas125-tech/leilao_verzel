import { z } from "zod";
import type {
  AuctioneerDashboard,
  AuditChain,
  Bid,
  BidderBidsAndWins,
  CatalogItem,
  Lot,
  MyDisputesResponse,
  PublicReceipt,
  TokenResponse,
  User,
  Wallet,
  WalletTransaction,
} from "../types/api.ts";

// E-13: validação em runtime nas bordas (HTTP e WebSocket).
//
// Antes, `apiRequest` fazia `return (await response.json()) as T` e os
// handlers de WS faziam `JSON.parse(...) as WsEventPayload`: um cast puro,
// sem nenhuma checagem. Uma resposta fora do contrato (campo faltando,
// tipo trocado, enum desconhecido) entrava na UI como se fosse válida e
// virava crash silencioso ou "[object Object]" na tela.
//
// Agora toda resposta passa por um schema zod antes de chegar à UI.
// Fora do contrato = erro claro e tratado, sem renderizar dado inválido.
//
// Os schemas são anotados com `z.ZodType<T>` usando os tipos de
// `types/api.ts`: se um campo mudar de um lado só, o typecheck quebra.

/** Erro lançado quando uma resposta HTTP está fora do contrato da API. */
export class ApiContractError extends Error {
  readonly context: string;
  readonly issues: string[];

  constructor(context: string, issues: string[]) {
    super(
      `Resposta fora do contrato da API (${context}): ${issues.join("; ")}`,
    );
    this.name = "ApiContractError";
    this.context = context;
    this.issues = issues;
  }
}

function describeIssues(error: z.ZodError): string[] {
  return error.issues.map((issue) => {
    const path = issue.path.length > 0 ? issue.path.join(".") : "(raiz)";
    return `${path}: ${issue.message}`;
  });
}

/**
 * Valida `data` contra `schema`. Devolve o dado tipado quando válido;
 * lança `ApiContractError` com os campos divergentes quando não.
 */
export function parseApiResponse<T>(
  schema: z.ZodType<T>,
  data: unknown,
  context: string,
): T {
  const result = schema.safeParse(data);
  if (!result.success) {
    throw new ApiContractError(context, describeIssues(result.error));
  }
  return result.data;
}

/**
 * Valida um frame de WebSocket já decodificado de JSON. Devolve o payload
 * tipado, ou `null` (com aviso claro no console) quando o frame está fora
 * do contrato — o chamador descarta o frame e mantém o último estado
 * válido, sem renderizar dado inválido.
 */
export function parseWsPayload<T>(
  schema: z.ZodType<T>,
  data: unknown,
  context: string,
): T | null {
  const result = schema.safeParse(data);
  if (!result.success) {
    console.warn(
      `Frame de WebSocket fora do contrato (${context}), descartado: ${describeIssues(result.error).join("; ")}`,
    );
    return null;
  }
  return result.data;
}

// ---------------------------------------------------------------------------
// Primitivos
// ---------------------------------------------------------------------------

const idSchema = z.string().min(1);
const centsSchema = z.number().int();
const timestampSchema = z.string().min(1);

/**
 * Atributos de obra (`attributes`/`attributes_json`): só valores
 * primitivos. Um objeto aninhado aqui era renderizado como
 * "[object Object]" (LotArtworkDetails); agora é rejeitado na borda.
 * Todos os produtores atuais (catálogo Cleveland, fallback local e seed)
 * emitem apenas strings.
 */
export const artworkAttributesSchema = z.record(
  z.string(),
  z.union([z.string(), z.number(), z.boolean(), z.null()]),
);

// ---------------------------------------------------------------------------
// HTTP — schemas por recurso
// ---------------------------------------------------------------------------

export const userSchema: z.ZodType<User> = z.object({
  id: idSchema,
  name: z.string(),
  email: z.string(),
  role: z.enum(["BIDDER", "AUCTIONEER"]),
  public_code: z.string(),
  masked_name: z.string(),
  created_at: timestampSchema,
});

export const tokenResponseSchema: z.ZodType<TokenResponse> = z.object({
  access_token: z.string().min(1),
  token_type: z.string(),
  user: userSchema,
});

export const walletSchema: z.ZodType<Wallet> = z.object({
  id: idSchema,
  user_id: idSchema,
  total_balance_cents: centsSchema,
  committed_balance_cents: centsSchema,
  available_balance_cents: centsSchema,
});

export const walletTransactionSchema: z.ZodType<WalletTransaction> = z.object({
  id: idSchema,
  wallet_id: idSchema,
  user_id: idSchema,
  lot_id: idSchema.nullable(),
  type: z.enum([
    "DEPOSIT",
    "BID_HOLD",
    "BID_RELEASE",
    "SETTLEMENT_DEBIT",
    "SETTLEMENT_CREDIT",
    "CANCEL_REFUND",
  ]),
  amount_cents: centsSchema,
  balance_after_cents: centsSchema,
  committed_after_cents: centsSchema,
  description: z.string(),
  created_at: timestampSchema,
});

export const catalogItemSchema: z.ZodType<CatalogItem> = z.object({
  external_id: z.string(),
  title: z.string(),
  artist: z.string(),
  date_display: z.string(),
  medium_display: z.string(),
  image_url: z.string(),
  attributes: artworkAttributesSchema,
  source: z.enum(["cleveland_art", "local_fallback"]),
  notice: z.string().nullable().optional(),
});

export const bidSchema: z.ZodType<Bid> = z.object({
  id: idSchema,
  lot_id: idSchema,
  bidder_masked_name: z.string(),
  sequence_number: z.number().int(),
  amount_cents: centsSchema,
  previous_hash: z.string(),
  current_hash: z.string(),
  extension_triggered: z.boolean(),
  created_at: timestampSchema,
  is_own_bid: z.boolean(),
});

const certificateSummarySchema = z.object({
  id: idSchema,
  receipt_code: z.string(),
  lot_id: idSchema,
  winner_masked_name: z.string(),
  final_amount_cents: centsSchema,
  final_bid_hash: z.string(),
  receipt_signature: z.string(),
  settled_at: timestampSchema,
  settled_at_iso: timestampSchema,
});

export const lotSchema: z.ZodType<Lot> = z.object({
  id: idSchema,
  lot_number: z.number().int(),
  external_artwork_id: z.string(),
  title: z.string(),
  artist: z.string(),
  date_display: z.string(),
  medium_display: z.string(),
  image_url: z.string(),
  attributes_json: artworkAttributesSchema,
  starting_bid_cents: centsSchema,
  min_increment_cents: centsSchema,
  current_bid_cents: centsSchema.nullable(),
  leader_masked_name: z.string().nullable(),
  start_time: timestampSchema,
  end_time: timestampSchema,
  original_end_time: timestampSchema,
  extension_count: z.number().int(),
  status: z.enum(["SCHEDULED", "LIVE", "ENDED", "CANCELLED"]),
  bid_count: z.number().int(),
  head_hash: z.string(),
  cancelled_at: timestampSchema.nullable(),
  settled_at: timestampSchema.nullable(),
  created_at: timestampSchema,
  certificate: certificateSummarySchema.nullable(),
  bids: z.array(bidSchema),
  is_user_leading: z.boolean(),
  has_user_participated: z.boolean(),
});

export const publicReceiptSchema: z.ZodType<PublicReceipt> = z.object({
  receipt_code: z.string(),
  lot_id: idSchema,
  lot_number: z.number().int(),
  title: z.string(),
  artist: z.string(),
  date_display: z.string(),
  medium_display: z.string(),
  image_url: z.string(),
  attributes_json: artworkAttributesSchema,
  winner_masked_name: z.string(),
  final_amount_cents: centsSchema,
  final_bid_hash: z.string(),
  receipt_signature: z.string(),
  settled_at: timestampSchema,
  settled_at_iso: timestampSchema,
  is_signature_valid: z.boolean(),
});

export const bidderBidsAndWinsSchema: z.ZodType<BidderBidsAndWins> = z.object({
  participated_lots: z.array(
    z.object({
      lot: lotSchema,
      my_highest_bid_cents: centsSchema,
      user_bid_status: z.enum(["WINNING", "OUTBID", "WON", "CANCELLED"]),
    }),
  ),
  won_lots: z.array(lotSchema),
});

export const myDisputesResponseSchema: z.ZodType<MyDisputesResponse> = z.object({
  counts: z.object({
    in_dispute: z.number().int(),
    won: z.number().int(),
    lost: z.number().int(),
  }),
  items: z.array(
    z.object({
      lot_id: idSchema,
      lot_number: z.number().int(),
      artwork_title: z.string(),
      artwork_artist: z.string(),
      artwork_image_url: z.string(),
      user_highest_bid_cents: centsSchema,
      user_bid_count: z.number().int(),
      current_bid_cents: centsSchema,
      ends_at_iso: timestampSchema,
      time_remaining_formatted: z.string(),
      // O backend emite CANCELLED para lote cancelado (services/lots.py),
      // além dos quatro status de disputa.
      status: z.enum(["WINNING", "OUTBID", "WON", "LOST", "CANCELLED"]),
      leader_pseudonym: z.string(),
      is_user_winning: z.boolean(),
    }),
  ),
});

export const auctioneerDashboardSchema: z.ZodType<AuctioneerDashboard> =
  z.object({
    total_revenue_cents: centsSchema,
    settled_with_winner_count: z.number().int(),
    active_lots_count: z.number().int(),
    lots: z.array(lotSchema),
  });

export const auditChainSchema: z.ZodType<AuditChain> = z.object({
  lot_id: idSchema,
  lot_number: z.number().int(),
  title: z.string(),
  genesis_hash: z.string(),
  lot_seal: z.string(),
  is_lot_seal_valid: z.boolean(),
  is_chain_valid: z.boolean(),
  is_intact: z.boolean(),
  total_bids: z.number().int(),
  head_hash: z.string(),
  broken_at_sequence: z.number().int().nullable(),
  tampered_at_sequence: z.number().int().nullable(),
  anomalies: z.array(z.string()),
  nodes: z.array(
    z.object({
      sequence_number: z.number().int(),
      bid_id: idSchema,
      bidder_masked_name: z.string(),
      bidder_pseudonym: z.string(),
      amount_cents: centsSchema,
      created_at_iso: timestampSchema,
      previous_hash: z.string(),
      expected_previous_hash: z.string(),
      stored_hash: z.string(),
      recalculated_hash: z.string(),
      stored_signature: z.string(),
      node_signature: z.string(),
      is_signature_valid: z.boolean(),
      is_valid: z.boolean(),
      status: z.enum(["valid", "invalid"]),
    }),
  ),
});

// ---------------------------------------------------------------------------
// WebSocket — pregão do lote (useLotWebSocket)
// ---------------------------------------------------------------------------

export const lotWsMessageSchema = z.discriminatedUnion("event", [
  z.object({
    event: z.literal("NEW_BID"),
    lot_id: idSchema,
    lot_number: z.number().int().optional(),
    title: z.string().optional(),
    current_bid_cents: centsSchema.nullable().optional(),
    bid_count: z.number().int().optional(),
    leader_masked_name: z.string().nullable().optional(),
    lot_end_time: timestampSchema.optional(),
    extension_count: z.number().int().optional(),
    current_hash: z.string().optional(),
    bid: bidSchema.optional(),
  }),
  z.object({
    event: z.literal("LOT_SETTLED"),
    lot_id: idSchema,
    certificate: certificateSummarySchema.nullable(),
  }),
  z.object({
    event: z.literal("LOT_CANCELLED"),
    lot_id: idSchema,
  }),
  z.object({
    event: z.literal("LOT_EXTENDED"),
    lot_id: idSchema,
    new_end_time: timestampSchema,
    extension_count: z.number().int(),
  }),
]);

export type LotWsMessage = z.infer<typeof lotWsMessageSchema>;

// ---------------------------------------------------------------------------
// WebSocket — notificações do usuário (NotificationContext)
// ---------------------------------------------------------------------------

export const notificationWsMessageSchema = z.discriminatedUnion("event", [
  z.object({
    type: z.literal("NOTIFICATION"),
    event: z.literal("OUTBID"),
    lot_id: idSchema,
    lot_number: z.number().int().optional(),
    artwork_title: z.string().optional(),
    new_highest_bid_cents: centsSchema,
    message: z.string().optional(),
    action_url: z.string().optional(),
  }),
  z.object({
    event: z.literal("LOT_EXTENDED"),
    lot_id: idSchema,
    new_end_time: timestampSchema.optional(),
    extension_count: z.number().int().optional(),
  }),
]);

export type NotificationWsMessage = z.infer<
  typeof notificationWsMessageSchema
>;

// ---------------------------------------------------------------------------
// localStorage — notificações persistidas (NotificationContext)
// ---------------------------------------------------------------------------

/** Notificação como gravada no localStorage (`createdAt` vira string ISO). */
export const storedNotificationSchema = z.object({
  id: z.string().min(1),
  type: z.enum(["OUTBID", "LOT_EXTENDED", "WON"]),
  title: z.string(),
  message: z.string(),
  lotId: z.string(),
  read: z.boolean(),
  createdAt: z
    .string()
    .refine((value) => !Number.isNaN(Date.parse(value)), {
      message: "data inválida",
    }),
  actionUrl: z.string(),
});

export type StoredNotification = z.infer<typeof storedNotificationSchema>;

/**
 * Lê as notificações persistidas validando item a item: entradas fora do
 * contrato são descartadas, as válidas são mantidas. JSON malformado ou
 * algo que não seja um array devolve lista vazia.
 */
export function parseStoredNotifications(raw: string): StoredNotification[] {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!Array.isArray(parsed)) return [];
  const valid: StoredNotification[] = [];
  for (const item of parsed) {
    const result = storedNotificationSchema.safeParse(item);
    if (result.success) valid.push(result.data);
  }
  return valid;
}
