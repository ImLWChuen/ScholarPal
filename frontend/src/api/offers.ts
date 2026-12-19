import { apiClient } from "./client";
import type { AwardOfferCreate, AwardOfferRead, AwardOfferUpdate } from "../types/api";

export async function listOffers(): Promise<AwardOfferRead[]> {
  return apiClient<AwardOfferRead[]>("/api/v1/offers");
}

export async function createOffer(payload: AwardOfferCreate): Promise<AwardOfferRead> {
  return apiClient<AwardOfferRead>("/api/v1/offers", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateOffer(
  offerId: string,
  payload: AwardOfferUpdate
): Promise<AwardOfferRead> {
  return apiClient<AwardOfferRead>(`/api/v1/offers/${encodeURIComponent(offerId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteOffer(offerId: string): Promise<{ message: string }> {
  return apiClient<{ message: string }>(`/api/v1/offers/${encodeURIComponent(offerId)}`, {
    method: "DELETE",
  });
}
