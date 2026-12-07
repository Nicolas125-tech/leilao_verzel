export type UserRole = "BIDDER" | "AUCTIONEER";

/**
 * Valor de atributo de obra: só primitivos (E-13). Objeto aninhado é
 * rejeitado na borda (services/apiSchemas.ts) em vez de virar
 * "[object Object]" na tela.
 */
export type ArtworkAttributeValue = string | number | boolean | null;
export type ArtworkAttributes = Record<string, ArtworkAttributeValue>;

export interface User {
  id: string;
  name: string;
  email: string;
  role: UserRole;
  public_code: string;
  masked_name: string;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export interface Wallet {
  id: string;
  user_id: string;
  total_balance_cents: number;
  committed_balance_cents: number;
  available_balance_cents: number;
}

export type TransactionType =
  | "DEPOSIT"
  | "BID_HOLD"
  | "BID_RELEASE"
  | "SETTLEMENT_DEBIT"
  | "SETTLEMENT_CREDIT"
  | "CANCEL_REFUND";

export interface WalletTransaction {
  id: string;
  wallet_id: string;
  user_id: string;
  lot_id: string | null;
  type: TransactionType;
  amount_cents: number;
  balance_after_cents: number;
  committed_after_cents: number;
  description: string;
  created_at: string;
}

export interface CatalogItem {
  external_id: string;
  title: string;
  artist: string;
  date_display: string;
  medium_display: string;
  image_url: string;
  attributes: ArtworkAttributes;
  source: "cleveland_art" | "local_fallback";
  notice?: string | null;
}

export interface Bid {
  id: string;
  lot_id: string;
  bidder_masked_name: string;
  sequence_number: number;
  amount_cents: number;
  previous_hash: string;
  current_hash: string;
  extension_triggered: boolean;
  created_at: string;
  is_own_bid: boolean;
}

export interface CertificateSummary {
  id: string;
  receipt_code: string;
  lot_id: string;
  winner_masked_name: string;
  final_amount_cents: number;
  final_bid_hash: string;
  receipt_signature: string;
  settled_at: string;
  settled_at_iso: string;
}

export type LotStatus = "SCHEDULED" | "LIVE" | "ENDED" | "CANCELLED";

export interface Lot {
  id: string;
  lot_number: number;
  external_artwork_id: string;
  title: string;
  artist: string;
  date_display: string;
  medium_display: string;
  image_url: string;
  attributes_json: ArtworkAttributes;
  starting_bid_cents: number;
  min_increment_cents: number;
  current_bid_cents: number | null;
  leader_masked_name: string | null;
  start_time: string;
  end_time: string;
  original_end_time: string;
  extension_count: number;
  status: LotStatus;
  bid_count: number;
  head_hash: string;
  cancelled_at: string | null;
  settled_at: string | null;
  created_at: string;
  certificate: CertificateSummary | null;
  bids: Bid[];
  is_user_leading: boolean;
  has_user_participated: boolean;
}

export interface LotCreatePayload {
  external_artwork_id: string;
  title: string;
  artist: string;
  date_display: string;
  medium_display: string;
  image_url: string;
  attributes_json: ArtworkAttributes;
  starting_bid_cents: number;
  min_increment_cents: number;
  start_time: string;
  end_time: string;
}

export interface PublicReceipt {
  receipt_code: string;
  lot_id: string;
  lot_number: number;
  title: string;
  artist: string;
  date_display: string;
  medium_display: string;
  image_url: string;
  attributes_json: ArtworkAttributes;
  winner_masked_name: string;
  final_amount_cents: number;
  final_bid_hash: string;
  receipt_signature: string;
  settled_at: string;
  settled_at_iso: string;
  is_signature_valid: boolean;
}

export interface ParticipatedLotItem {
  lot: Lot;
  my_highest_bid_cents: number;
  user_bid_status: "WINNING" | "OUTBID" | "WON" | "CANCELLED";
}

export interface BidderBidsAndWins {
  participated_lots: ParticipatedLotItem[];
  won_lots: Lot[];
}

export interface DisputeCounts {
  in_dispute: number;
  won: number;
  lost: number;
}

// CANCELLED: o backend emite esse status para lote cancelado.
export type DisputeStatus = "WINNING" | "OUTBID" | "WON" | "LOST" | "CANCELLED";

export interface DisputeItem {
  lot_id: string;
  lot_number: number;
  artwork_title: string;
  artwork_artist: string;
  artwork_image_url: string;
  user_highest_bid_cents: number;
  user_bid_count: number;
  current_bid_cents: number;
  ends_at_iso: string;
  time_remaining_formatted: string;
  status: DisputeStatus;
  leader_pseudonym: string;
  is_user_winning: boolean;
}

export interface MyDisputesResponse {
  counts: DisputeCounts;
  items: DisputeItem[];
}

export interface AuctioneerDashboard {
  total_revenue_cents: number;
  settled_with_winner_count: number;
  active_lots_count: number;
  lots: Lot[];
}

export interface AuditNode {
  sequence_number: number;
  bid_id: string;
  bidder_masked_name: string;
  bidder_pseudonym: string;
  amount_cents: number;
  created_at_iso: string;
  previous_hash: string;
  expected_previous_hash: string;
  stored_hash: string;
  recalculated_hash: string;
  stored_signature: string;
  node_signature: string;
  is_signature_valid: boolean;
  is_valid: boolean;
  status: "valid" | "invalid";
}

export interface AuditChain {
  lot_id: string;
  lot_number: number;
  title: string;
  genesis_hash: string;
  lot_seal: string;
  is_lot_seal_valid: boolean;
  is_chain_valid: boolean;
  is_intact: boolean;
  total_bids: number;
  head_hash: string;
  broken_at_sequence: number | null;
  tampered_at_sequence: number | null;
  anomalies: string[];
  nodes: AuditNode[];
}
