import { apiClient } from "./client";
import type { AwardOfferCreate, AwardOfferRead, AwardOfferUpdate } from "../types/api";

const PAGE_SIZE = 100;
const MAX_PAGES = 20;

export async function listOffers(): Promise<AwardOfferRead[]> {
  const all: AwardOfferRead[] = [];
  for (let pageIndex = 0; pageIndex < MAX_PAGES; pageIndex += 1) {
    const skip = pageIndex * PAGE_SIZE;
    const page = await apiClient<AwardOfferRead[]>(
      `/api/v1/offers?skip=${skip}&limit=${PAGE_SIZE}`
    );
    all.push(...page);
    if (page.length < PAGE_SIZE) {
      break;
    }
  }
  return all;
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
