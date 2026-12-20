import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  completeOAuthRegistrationApi,
  fetchCurrentUser,
  linkOAuthAccount,
  loginUser,
  logoutUser,
  refreshAccessToken,
  registerUser,
  UserDto,
} from "../../api/auth";
import { setAccessToken } from "../../api/client";

export class PostRegistrationLoginError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "PostRegistrationLoginError";
  }
}

interface AuthContextValue {
  user: UserDto | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  login: (email: string, password: string) => Promise<UserDto>;
  register: (
    email: string,
    password: string,
    fullName: string,
    acceptTerms: boolean
  ) => Promise<UserDto>;
  completeOAuthLink: (linkToken: string, password: string) => Promise<UserDto>;
  completeOAuthRegistration: (
    signupToken: string,
    fullName: string | undefined,
    acceptTerms: boolean
  ) => Promise<UserDto>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<UserDto | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const sessionEpochRef = useRef(0);
  const queryClient = useQueryClient();

  useEffect(() => {
    let cancelled = false;
    const restoreEpoch = sessionEpochRef.current;
    async function restoreSession() {
      try {
        await refreshAccessToken();
        const me = await fetchCurrentUser();
        if (!cancelled && sessionEpochRef.current === restoreEpoch) {
          setUser(me);
        }
      } catch {
        if (!cancelled && sessionEpochRef.current === restoreEpoch) {
          setAccessToken(null);
          setUser(null);
        }
      } finally {
        if (!cancelled) {
          setIsLoading(false);
        }
      }
    }
    restoreSession();
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (email: string, password: string): Promise<UserDto> => {
    sessionEpochRef.current += 1;
    queryClient.clear();
    const res = await loginUser({ email, password });
    setUser(res.user);
    return res.user;
  }, [queryClient]);

  const register = useCallback(
    async (
      email: string,
      password: string,
      fullName: string,
      acceptTerms: boolean
    ): Promise<UserDto> => {
      sessionEpochRef.current += 1;
      await registerUser({
        email,
        password,
        full_name: fullName,
        accept_terms: acceptTerms,
      });
      try {
        const res = await loginUser({ email, password });
        setUser(res.user);
        return res.user;
      } catch {
        throw new PostRegistrationLoginError(
          "Your student account was created, but automatic sign-in failed. Please sign in with your new account."
        );
      }
    },
    []
  );

  const completeOAuthLink = useCallback(
    async (linkToken: string, password: string): Promise<UserDto> => {
      sessionEpochRef.current += 1;
      const res = await linkOAuthAccount({ link_token: linkToken, password });
      setUser(res.user);
      return res.user;
    },
    []
  );

  const completeOAuthRegistration = useCallback(
    async (
      signupToken: string,
      fullName: string | undefined,
      acceptTerms: boolean
    ): Promise<UserDto> => {
      sessionEpochRef.current += 1;
      const res = await completeOAuthRegistrationApi({
        signup_token: signupToken,
        full_name: fullName,
        accept_terms: acceptTerms,
      });
      setUser(res.user);
      return res.user;
    },
    []
  );

  const logout = useCallback(async (): Promise<void> => {
    sessionEpochRef.current += 1;
    try {
      await logoutUser();
    } finally {
      setUser(null);
      queryClient.clear();
    }
  }, [queryClient]);

  return (
    <AuthContext.Provider
      value={{
        user,
        isAuthenticated: user !== null,
        isLoading,
        login,
        register,
        completeOAuthLink,
        completeOAuthRegistration,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
