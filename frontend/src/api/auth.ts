import { apiClient, resolveApiBaseUrl, setAccessToken } from "./client";

export interface UserDto {
  id: string;
  email: string;
  full_name: string;
  role: "student" | "administrator";
  is_active: boolean;
  is_verified: boolean;
  created_at: string;
  updated_at: string;
}

export interface RegisterRequestDto {
  email: string;
  password: string;
  full_name: string;
  accept_terms: boolean;
}

export interface LoginRequestDto {
  email: string;
  password: string;
}

export interface TokenResponseDto {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: UserDto;
}

export interface RefreshTokenResponseDto {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export async function registerUser(data: RegisterRequestDto): Promise<UserDto> {
  return apiClient<UserDto>("/api/v1/auth/register", {
    method: "POST",
    body: JSON.stringify(data),
    skipAuthRefresh: true,
  });
}

export async function loginUser(data: LoginRequestDto): Promise<TokenResponseDto> {
  const res = await apiClient<TokenResponseDto>("/api/v1/auth/login", {
    method: "POST",
    body: JSON.stringify(data),
    skipAuthRefresh: true,
  });
  setAccessToken(res.access_token);
  return res;
}

export async function refreshAccessToken(): Promise<RefreshTokenResponseDto> {
  const res = await apiClient<RefreshTokenResponseDto>("/api/v1/auth/refresh", {
    method: "POST",
    skipAuthRefresh: true,
  });
  setAccessToken(res.access_token);
  return res;
}

export async function fetchCurrentUser(): Promise<UserDto> {
  return apiClient<UserDto>("/api/v1/auth/me");
}

export async function logoutUser(): Promise<void> {
  try {
    await apiClient<{ message: string }>("/api/v1/auth/logout", {
      method: "POST",
      skipAuthRefresh: true,
    });
  } finally {
    setAccessToken(null);
  }
}


export interface OAuthLinkRequestDto {
  link_token: string;
  password: string;
}

export async function linkOAuthAccount(
  data: OAuthLinkRequestDto
): Promise<TokenResponseDto> {
  const res = await apiClient<TokenResponseDto>("/api/v1/auth/oauth/link", {
    method: "POST",
    body: JSON.stringify(data),
    skipAuthRefresh: true,
  });
  setAccessToken(res.access_token);
  return res;
}

export interface OAuthProvidersStatusDto {
  google: boolean;
  apple: boolean;
}

export interface LinkedOAuthAccountItemDto {
  provider: "google" | "apple";
  linked: boolean;
  provider_email: string | null;
  linked_at: string | null;
}

export interface LinkedOAuthAccountsResponseDto {
  has_password: boolean;
  providers_available: OAuthProvidersStatusDto;
  accounts: LinkedOAuthAccountItemDto[];
}

export interface OAuthLinkStartResponseDto {
  authorize_url: string;
}

export async function fetchOAuthProvidersStatus(): Promise<OAuthProvidersStatusDto> {
  return apiClient<OAuthProvidersStatusDto>("/api/v1/auth/oauth/providers", {
    skipAuthRefresh: true,
  });
}

export async function fetchLinkedOAuthAccounts(): Promise<LinkedOAuthAccountsResponseDto> {
  return apiClient<LinkedOAuthAccountsResponseDto>("/api/v1/auth/oauth/accounts");
}

export async function startOAuthAccountLink(
  provider: "google" | "apple",
  nextPath = "/profile"
): Promise<OAuthLinkStartResponseDto> {
  const query = nextPath ? `?next=${encodeURIComponent(nextPath)}` : "";
  return apiClient<OAuthLinkStartResponseDto>(
    `/api/v1/auth/oauth/${provider}/link-start${query}`,
    {
      method: "POST",
    }
  );
}

export function getOAuthLoginUrl(
  provider: "google" | "apple",
  nextPath?: string,
  rawApiUrl?: string | null,
  isProd?: boolean
): string {
  const apiBase =
    rawApiUrl !== undefined || isProd !== undefined
      ? resolveApiBaseUrl(rawApiUrl, isProd)
      : resolveApiBaseUrl();
  const query = nextPath ? `?next=${encodeURIComponent(nextPath)}` : "";
  return `${apiBase}/api/v1/auth/oauth/${provider}/login${query}`;
}


export async function requestPasswordReset(email: string): Promise<{ message: string }> {
  return apiClient<{ message: string }>("/api/v1/auth/forgot-password", {
    method: "POST",
    body: JSON.stringify({ email }),
    skipAuthRefresh: true,
  });
}

export async function confirmPasswordReset(
  token: string,
  newPassword: string
): Promise<{ message: string }> {
  return apiClient<{ message: string }>("/api/v1/auth/reset-password", {
    method: "POST",
    body: JSON.stringify({ token, new_password: newPassword }),
    skipAuthRefresh: true,
  });
}

export async function changeAccountPassword(
  currentPassword: string,
  newPassword: string
): Promise<{ message: string }> {
  return apiClient<{ message: string }>("/api/v1/auth/change-password", {
    method: "POST",
    body: JSON.stringify({
      current_password: currentPassword,
      new_password: newPassword,
    }),
  });
}

export interface OAuthCompleteRegistrationDto {
  signup_token: string;
  full_name?: string;
  accept_terms: boolean;
}

export async function completeOAuthRegistrationApi(
  data: OAuthCompleteRegistrationDto
): Promise<TokenResponseDto> {
  const res = await apiClient<TokenResponseDto>("/api/v1/auth/oauth/complete-registration", {
    method: "POST",
    body: JSON.stringify(data),
    skipAuthRefresh: true,
  });
  setAccessToken(res.access_token);
  return res;
}
