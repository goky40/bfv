import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Session } from "@supabase/supabase-js";
import { formatValue } from "../lib/bfvMath";
import { supabase } from "../lib/supabase";
import {
  BagEntry,
  BagSnapshotRow,
  MarketListingRow,
  SavedListingRow,
  TradeOfferRow,
} from "../lib/types";

export interface OfferCardPayload {
  offering_text: string;
  wanting_text: string;
  offering_bfv: number;
  wanting_bfv: number;
  beli_ok: boolean;
  mode: string;
}

export function buildOfferCardPayload(
  offer: TradeOfferRow,
  listing: MarketListingRow
): OfferCardPayload {
  const offerText = (offer.offered_json ?? [])
    .map((x) => `${x.qty > 1 ? `${x.qty}× ` : ""}${x.name}${x.mode === "perm" ? " (Perm)" : ""}`)
    .join(" + ");
  const cashExtras: string[] = [];
  if (offer.cash_offer_egp) cashExtras.push(`${offer.cash_offer_egp} EGP`);
  if (offer.cash_offer_usdt) cashExtras.push(`$${offer.cash_offer_usdt}`);
  const bidderSide = [offerText, ...cashExtras].filter(Boolean).join(" + ") || "Offer";

  const sellerSide =
    (listing.offering_json ?? [])
      .map((x) => `${x.qty > 1 ? `${x.qty}× ` : ""}${x.name}${x.mode === "perm" ? " (Perm)" : ""}`)
      .join(" + ") || `#${listing.id}`;

  return {
    offering_text: bidderSide,
    wanting_text: sellerSide,
    offering_bfv: offer.offered_bfv || 0,
    wanting_bfv: listing.offering_bfv || 0,
    beli_ok: Boolean(listing.beli_ok),
    mode: listing.mode || "physical",
  };
}

export function verifyOfferingAgainstBag(
  bag: BagSnapshotRow | null | undefined,
  offering: BagEntry[]
): boolean {
  if (!bag || !bag.desktop_verified || offering.length === 0) {
    return false;
  }
  const counts = new Map<string, number>();
  for (const item of bag.items_json ?? []) {
    counts.set(item.slug, (counts.get(item.slug) ?? 0) + Math.max(1, item.qty || 1));
  }
  const needed = new Map<string, number>();
  for (const off of offering) {
    if (off.mode === "perm") {
      return false;
    }
    needed.set(off.slug, (needed.get(off.slug) ?? 0) + Math.max(1, off.qty || 1));
  }
  for (const [slug, reqQty] of needed.entries()) {
    if ((counts.get(slug) ?? 0) < reqQty) {
      return false;
    }
  }
  return true;
}

export function useTradesHub(
  session: Session | null,
  listings: MarketListingRow[] = [],
  onRefreshPublicData?: () => void
) {
  const userId = session?.user?.id ?? null;
  const onRefreshRef = useRef(onRefreshPublicData);
  onRefreshRef.current = onRefreshPublicData;
  const [savedListingIds, setSavedListingIds] = useState<Set<number>>(new Set());
  const [offers, setOffers] = useState<TradeOfferRow[]>([]);
  const [loading, setLoading] = useState(false);

  const listingsMap = useMemo(() => {
    const m = new Map<number, MarketListingRow>();
    for (const l of listings) m.set(l.id, l);
    return m;
  }, [listings]);

  const loadHubState = useCallback(async () => {
    if (!userId) {
      setSavedListingIds(new Set());
      setOffers([]);
      return;
    }
    setLoading(true);
    try {
      const [{ data: savedRows }, { data: offerRows }] = await Promise.all([
        supabase
          .from("saved_listings")
          .select("listing_id")
          .eq("user_id", userId),
        supabase
          .from("trade_offers")
          .select("*")
          .order("updated_at", { ascending: false })
          .limit(120),
      ]);

      if (savedRows) {
        setSavedListingIds(
          new Set((savedRows as SavedListingRow[]).map((r) => Number(r.listing_id)))
        );
      }
      if (offerRows) {
        setOffers(offerRows as TradeOfferRow[]);
      }
    } finally {
      setLoading(false);
    }
  }, [userId]);

  useEffect(() => {
    loadHubState();
  }, [loadHubState]);

  useEffect(() => {
    if (!userId) return;
    const ch = supabase
      .channel(`bfv-trade-offers-${userId}`)
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "trade_offers" },
        () => {
          loadHubState();
          onRefreshRef.current?.();
        }
      )
      .subscribe();
    return () => {
      supabase.removeChannel(ch);
    };
  }, [userId, loadHubState]);

  const toggleSaveListing = useCallback(
    async (listingId: number): Promise<boolean> => {
      if (!userId) return false;
      const isSaved = savedListingIds.has(listingId);
      if (isSaved) {
        const { error } = await supabase
          .from("saved_listings")
          .delete()
          .eq("user_id", userId)
          .eq("listing_id", listingId);
        if (!error) {
          setSavedListingIds((prev) => {
            const next = new Set(prev);
            next.delete(listingId);
            return next;
          });
          return true;
        }
        return false;
      }

      const { error } = await supabase.from("saved_listings").insert({
        user_id: userId,
        listing_id: listingId,
      });
      if (!error) {
        setSavedListingIds((prev) => {
          const next = new Set(prev);
          next.add(listingId);
          return next;
        });
        return true;
      }
      return false;
    },
    [userId, savedListingIds]
  );

  const submitOffer = useCallback(
    async (params: {
      listingId: number;
      offeredItems: BagEntry[];
      offeredBfv: number;
      cashOfferEgp: number | null;
      cashOfferUsdt: number | null;
      note: string;
      dmRoomKey: string;
    }): Promise<{ ok: boolean; error?: string; offer?: TradeOfferRow }> => {
      if (!userId) {
        return { ok: false, error: "Not signed in." };
      }
      const { data, error } = await supabase
        .from("trade_offers")
        .insert({
          listing_id: params.listingId,
          bidder_id: userId,
          offered_json: params.offeredItems,
          offered_bfv: Math.max(0, Math.round(params.offeredBfv)),
          cash_offer_egp: params.cashOfferEgp,
          cash_offer_usdt: params.cashOfferUsdt,
          note: params.note.trim().slice(0, 240),
          dm_room_key: params.dmRoomKey,
        })
        .select()
        .single();

      if (error) {
        return { ok: false, error: error.message };
      }
      const created = data as TradeOfferRow | null;
      if (created) {
        setOffers((prev) => [created, ...prev.filter((o) => o.id !== created.id)]);
      }
      return { ok: true, offer: created ?? undefined };
    },
    [userId]
  );

  const updateOfferStatus = useCallback(
    async (
      offerId: number,
      status: "accepted" | "declined" | "withdrawn"
    ): Promise<{ ok: boolean; error?: string }> => {
      if (!userId) return { ok: false, error: "Not signed in." };
      const { data, error } = await supabase
        .from("trade_offers")
        .update({ status, updated_at: new Date().toISOString() })
        .eq("id", offerId)
        .select()
        .single();
      if (error) {
        return { ok: false, error: error.message };
      }
      if (data) {
        const updated = data as TradeOfferRow;
        setOffers((prev) => prev.map((o) => (o.id === offerId ? updated : o)));
      }
      return { ok: true };
    },
    [userId]
  );

  const acceptOfferWithDealRoom = useCallback(
    async (
      offer: TradeOfferRow,
      listing: MarketListingRow
    ): Promise<{ ok: boolean; roomKey?: string; bidderId?: string; error?: string }> => {
      if (!userId) return { ok: false, error: "Not signed in." };
      const offerCard = buildOfferCardPayload(offer, listing);
      const { data, error } = await supabase.rpc("bfv_accept_trade_offer", {
        p_offer_id: offer.id,
        p_offer_card: offerCard,
      });
      if (error) {
        return { ok: false, error: error.message };
      }
      const res = (data ?? {}) as { ok?: boolean; room_key?: string; bidder_id?: string };
      await loadHubState();
      onRefreshRef.current?.();
      return {
        ok: true,
        roomKey: res.room_key || offer.dm_room_key,
        bidderId: res.bidder_id || offer.bidder_id,
      };
    },
    [userId, loadHubState, onRefreshPublicData]
  );

  const confirmTradeDeal = useCallback(
    async (
      offerId: number
    ): Promise<{
      ok: boolean;
      completed?: boolean;
      sellerConfirmed?: boolean;
      bidderConfirmed?: boolean;
      error?: string;
    }> => {
      if (!userId) return { ok: false, error: "Not signed in." };
      const { data, error } = await supabase.rpc("bfv_confirm_trade_deal", {
        p_offer_id: offerId,
      });
      if (error) {
        return { ok: false, error: error.message };
      }
      const res = (data ?? {}) as {
        ok?: boolean;
        completed?: boolean;
        seller_confirmed?: boolean;
        bidder_confirmed?: boolean;
      };
      await loadHubState();
      onRefreshRef.current?.();
      return {
        ok: true,
        completed: Boolean(res.completed),
        sellerConfirmed: Boolean(res.seller_confirmed),
        bidderConfirmed: Boolean(res.bidder_confirmed),
      };
    },
    [userId, loadHubState, onRefreshPublicData]
  );

  const hasActiveTradeWith = useCallback(
    (otherUid: string): boolean => {
      if (!userId || !otherUid || userId === otherUid) return false;
      for (const o of offers) {
        if (o.status !== "pending" && o.status !== "accepted" && o.status !== "completed") {
          continue;
        }
        const lst = listingsMap.get(o.listing_id);
        if (o.bidder_id === userId && lst?.seller_id === otherUid) return true;
        if (o.bidder_id === otherUid && lst?.seller_id === userId) return true;
        // Fallback if parent listing already completed and filtered out of active listings:
        // match canonical dm_room_key containing both UIDs
        if (o.dm_room_key && o.dm_room_key.includes(otherUid) && o.dm_room_key.includes(userId)) {
          return true;
        }
      }
      return false;
    },
    [userId, offers, listingsMap]
  );

  const getActiveDealsWith = useCallback(
    (otherUid: string): Array<{ offer: TradeOfferRow; listing: MarketListingRow | undefined; role: "seller" | "bidder" }> => {
      if (!userId || !otherUid || userId === otherUid) return [];
      const matches: Array<{ offer: TradeOfferRow; listing: MarketListingRow | undefined; role: "seller" | "bidder" }> = [];
      for (const o of offers) {
        if (o.status !== "pending" && o.status !== "accepted" && o.status !== "completed") {
          continue;
        }
        const lst = listingsMap.get(o.listing_id);
        const matchesPeer =
          (o.bidder_id === userId && lst?.seller_id === otherUid) ||
          (o.bidder_id === otherUid && lst?.seller_id === userId) ||
          Boolean(o.dm_room_key && o.dm_room_key.includes(otherUid) && o.dm_room_key.includes(userId));
        if (!matchesPeer) continue;
        matches.push({
          offer: o,
          listing: lst,
          role: o.bidder_id === userId ? "bidder" : "seller",
        });
      }
      return matches;
    },
    [userId, offers, listingsMap]
  );

  const submitTraderReview = useCallback(
    async (params: {
      sellerId: string;
      listingId: number | null;
      rating: number;
      comment: string;
    }): Promise<{ ok: boolean; error?: string }> => {
      if (!userId) return { ok: false, error: "Not signed in." };
      const { error } = await supabase.from("seller_reviews").insert({
        reviewer_id: userId,
        seller_id: params.sellerId,
        listing_id: params.listingId,
        rating: Math.max(1, Math.min(5, Math.round(params.rating))),
        comment: params.comment.trim().slice(0, 240),
      });
      if (error) return { ok: false, error: error.message };
      return { ok: true };
    },
    [userId]
  );

  const sentOffers = useMemo(
    () => (userId ? offers.filter((o) => o.bidder_id === userId) : []),
    [offers, userId]
  );

  const incomingOffers = useMemo(
    () => (userId ? offers.filter((o) => o.bidder_id !== userId) : []),
    [offers, userId]
  );

  return {
    loading,
    savedListingIds,
    offers,
    sentOffers,
    incomingOffers,
    toggleSaveListing,
    submitOffer,
    updateOfferStatus,
    acceptOfferWithDealRoom,
    confirmTradeDeal,
    hasActiveTradeWith,
    getActiveDealsWith,
    submitTraderReview,
    refreshHub: loadHubState,
    formatOfferSummary: (o: TradeOfferRow) =>
      `${(o.offered_json ?? []).map((x) => x.name).join(" + ")} (${formatValue(o.offered_bfv)})`,
  };
}
