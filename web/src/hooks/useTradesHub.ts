import { useCallback, useEffect, useMemo, useState } from "react";
import { Session } from "@supabase/supabase-js";
import { supabase } from "../lib/supabase";
import {
  BagEntry,
  BagSnapshotRow,
  SavedListingRow,
  TradeOfferRow,
} from "../lib/types";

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
  // Require every offered item to be present with sufficient quantity in synced physical bag
  const needed = new Map<string, number>();
  for (const off of offering) {
    if (off.mode === "perm") {
      // Perm items are Robux gift/gamepass items not stored in desktop physical treasure scan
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

export function useTradesHub(session: Session | null) {
  const userId = session?.user?.id ?? null;
  const [savedListingIds, setSavedListingIds] = useState<Set<number>>(new Set());
  const [offers, setOffers] = useState<TradeOfferRow[]>([]);
  const [loading, setLoading] = useState(false);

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
          .order("created_at", { ascending: false })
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
    }): Promise<{ ok: boolean; error?: string }> => {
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
      if (data) {
        const created = data as TradeOfferRow;
        setOffers((prev) => [created, ...prev.filter((o) => o.id !== created.id)]);
      }
      return { ok: true };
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
    refreshHub: loadHubState,
  };
}
