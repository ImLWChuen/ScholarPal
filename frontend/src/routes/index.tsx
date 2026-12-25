import { createBrowserRouter } from "react-router-dom";
import { Layout } from "../components/Layout";
import { ProtectedRoute } from "../components/ProtectedRoute";
import { DashboardPage } from "../pages/DashboardPage";
import { ProfileChangePage } from "../pages/ProfileChangePage";
import { ProfilePage } from "../pages/ProfilePage";
import { ScholarshipsPage } from "../pages/ScholarshipsPage";
import { ScholarshipDetailPage } from "../pages/ScholarshipDetailPage";
import { ApplicationsPage } from "../pages/ApplicationsPage";
import { InterviewsPage } from "../pages/InterviewsPage";
import { ComparisonPage } from "../pages/ComparisonPage";
import { AdminPage } from "../pages/AdminPage";
import { LoginPage } from "../pages/LoginPage";
import { RegisterPage } from "../pages/RegisterPage";
import { FinishSignupPage } from "../pages/FinishSignupPage";
import { ForgotPasswordPage } from "../pages/ForgotPasswordPage";
import { ResetPasswordPage } from "../pages/ResetPasswordPage";
import { TermsOfServicePage } from "../pages/TermsOfServicePage";
import { PrivacyNoticePage } from "../pages/PrivacyNoticePage";
import { UnsubscribePage } from "../pages/UnsubscribePage";
import { NotFoundPage } from "../pages/NotFoundPage";
import { EligibilityPage } from "../pages/EligibilityPage";
import { ReportPage } from "../pages/ReportPage";

import { LandingPage } from "../pages/LandingPage";

export const router = createBrowserRouter([
  { path: "/", element: <LandingPage /> },
  {
    path: "/login",
    element: <LoginPage />,
  },
  {
    path: "/register",
    element: <RegisterPage />,
  },
  {
    path: "/finish-signup",
    element: <FinishSignupPage />,
  },
  {
    path: "/forgot-password",
    element: <ForgotPasswordPage />,
  },
  {
    path: "/reset-password",
    element: <ResetPasswordPage />,
  },
  {
    path: "/terms",
    element: <TermsOfServicePage />,
  },
  {
    path: "/privacy",
    element: <PrivacyNoticePage />,
  },
  {
    path: "/unsubscribe",
    element: <UnsubscribePage />,
  },
  {
    element: <Layout />,
    children: [
      {
        path: "dashboard",
        element: (
          <ProtectedRoute requiredRole="student" guestDestination="/">
            <DashboardPage />
          </ProtectedRoute>
        ),
      },
      {
        path: "profile",
        element: (
          <ProtectedRoute requiredRole="student">
            <ProfilePage />
          </ProtectedRoute>
        ),
      },
      {
        path: "profile/changes",
        element: (
          <ProtectedRoute requiredRole="student">
            <ProfileChangePage />
          </ProtectedRoute>
        ),
      },
      {
        path: "eligibility",
        element: (
          <ProtectedRoute requiredRole="student">
            <EligibilityPage />
          </ProtectedRoute>
        ),
      },
      {
        path: "scholarships",
        element: <ScholarshipsPage />,
      },
      {
        path: "scholarships/:id",
        element: <ScholarshipDetailPage />,
      },
      {
        path: "applications",
        element: (
          <ProtectedRoute requiredRole="student">
            <ApplicationsPage />
          </ProtectedRoute>
        ),
      },
      {
        path: "interviews",
        element: (
          <ProtectedRoute requiredRole="student">
            <InterviewsPage />
          </ProtectedRoute>
        ),
      },
      {
        path: "comparison",
        element: (
          <ProtectedRoute requiredRole="student">
            <ComparisonPage />
          </ProtectedRoute>
        ),
      },
      {
        path: "report",
        element: (
          <ProtectedRoute>
            <ReportPage />
          </ProtectedRoute>
        ),
      },
      {
        path: "admin",
        element: (
          <ProtectedRoute requiredRole="administrator">
            <AdminPage />
          </ProtectedRoute>
        ),
      },
      {
        path: "*",
        element: <NotFoundPage />,
      },
    ],
  },
]);
