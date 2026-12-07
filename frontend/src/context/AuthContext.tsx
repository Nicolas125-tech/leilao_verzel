import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";
import { authApi, getStoredRefreshToken, getStoredToken, setStoredRefreshToken, setStoredToken } from "../services/api.ts";
import type { User, UserRole } from "../types/api.ts";

export interface SeedAccountPreset {
  label: string;
  roleLabel: string;
  maskedName: string;
  email: string;
  password: string;
  role: UserRole;
  defaultDepositCents: number;
}

export const SEED_ACCOUNTS: SeedAccountPreset[] = [
  {
    label: "Helena Curadora",
    roleLabel: "LEILOEIRA",
    maskedName: "(H***a C.)",
    email: "curador@verzel.com.br",
    password: "Verzel2026!",
    role: "AUCTIONEER",
    defaultDepositCents: 0,
  },
  {
    label: "Nicolas Brito",
    roleLabel: "LICITANTE 1",
    maskedName: "(N***s B.)",
    email: "nicolas@verzel.com.br",
    password: "Verzel2026!",
    role: "BIDDER",
    defaultDepositCents: 1500000,
  },
  {
    label: "Marina Silva",
    roleLabel: "LICITANTE 2",
    maskedName: "(M***a S.)",
    email: "marina@verzel.com.br",
    password: "Verzel2026!",
    role: "BIDDER",
    defaultDepositCents: 1200000,
  },
];

interface AuthContextValue {
  user: User | null;
  isLoading: boolean;
  login: (email: string, password: string) => Promise<User>;
  register: (
    name: string,
    email: string,
    password: string,
  ) => Promise<User>;
  quickSeedLogin: (preset: SeedAccountPreset) => Promise<User>;
  logout: () => void;
  // E-8: a troca de senha revoga a sessão antiga no servidor; este método
  // guarda o par novo devolvido pela API para a sessão continuar válida.
  changePassword: (
    currentPassword: string,
    newPassword: string,
  ) => Promise<User>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);

  const loadSession = useCallback(async () => {
    const token = getStoredToken();
    if (!token) {
      setUser(null);
      setIsLoading(false);
      return;
    }

    try {
      const me = await authApi.me();
      setUser(me);
    } catch {
      // Sessão morta (nem o refresh salvou): limpa os dois tokens.
      setStoredToken(null);
      setStoredRefreshToken(null);
      setUser(null);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSession();
  }, [loadSession]);

  const login = async (email: string, password: string): Promise<User> => {
    const res = await authApi.login(email, password);
    setStoredToken(res.access_token);
    setStoredRefreshToken(res.refresh_token);
    setUser(res.user);
    return res.user;
  };

  const register = async (
    name: string,
    email: string,
    password: string,
  ): Promise<User> => {
    const res = await authApi.register(name, email, password);
    setStoredToken(res.access_token);
    setStoredRefreshToken(res.refresh_token);
    setUser(res.user);
    return res.user;
  };

  const quickSeedLogin = (preset: SeedAccountPreset): Promise<User> =>
    login(preset.email, preset.password);

  const changePassword = async (
    currentPassword: string,
    newPassword: string,
  ): Promise<User> => {
    const res = await authApi.changePassword(currentPassword, newPassword);
    setStoredToken(res.access_token);
    setStoredRefreshToken(res.refresh_token);
    setUser(res.user);
    return res.user;
  };

  const logout = useCallback(() => {
    // E-8: revoga o refresh no servidor para a sessão não sobreviver em
    // outro lugar; a sessão local morre imediatamente, sem esperar a rede.
    const refreshToken = getStoredRefreshToken();
    if (refreshToken) {
      void authApi.logout(refreshToken).catch(() => {
        // O logout local já aconteceu; falha de rede aqui não recria sessão.
      });
    }
    setStoredToken(null);
    setStoredRefreshToken(null);
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider
      value={{
        user,
        isLoading,
        login,
        register,
        quickSeedLogin,
        logout,
        changePassword,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth deve ser utilizado dentro de um AuthProvider");
  }
  return ctx;
}
