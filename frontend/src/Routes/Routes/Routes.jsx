import { createBrowserRouter, Navigate } from "react-router-dom";
import lazyPage from "../lazyPage";
import App from "../../App";
import Home from "../../components/Pages/Home/Home.jsx";
import Login from "../../components/Shared/Login/Login.jsx";
import Signup from "../../components/Shared/Singup/Singup.jsx";
import ForgetPassword from "../../components/Shared/ForgetPassword/forgetpassword.jsx";
import PrivateRoute from "../PrivateRoute/Privateroute.jsx";
import AdminRoute from "../AdminRoute/AdminRoute.jsx";
import CompanyOrAdminRoute from "../CompanyOrAdminRoute/CompanyOrAdminRoute.jsx";
import UserRoute from "../UserRoute/UserRoute.jsx";

const About = lazyPage(() => import("../../components/Pages/About/About.jsx"));
const Profile = lazyPage(() => import("../../components/Pages/Profile/Profile.jsx"));
const Dashboard = lazyPage(() => import("../../components/Pages/Dashboard/Dashboard.jsx"));
const DashboardLayout = lazyPage(() => import("../../components/Shared/DashboardLayout/DashboardLayout.jsx"));
const UploadVideo = lazyPage(() => import("../../components/Pages/Dashboard/Admin/UploadVideo.jsx"));
const VideoDetail = lazyPage(() => import("../../components/Shared/VideoPlayer/VideoDetail.jsx"));
const Video = lazyPage(() => import("../../components/Pages/Video/Video.jsx"));
const DeviceManager = lazyPage(() => import("../../components/Shared/DeviceManager/DeviceManager.jsx"));
const UserWatchHistory = lazyPage(() => import("../../components/Pages/Dashboard/User/UserWatchHistory.jsx"));
const AdminVideos = lazyPage(() => import("../../components/Pages/Dashboard/Admin/AdminVideos.jsx"));
const EditVideo = lazyPage(() => import("../../components/Pages/Dashboard/Admin/EditVideo.jsx"));
const AdminRoleManagement = lazyPage(() => import("../../components/Pages/Dashboard/Admin/AdminRoleManagement.jsx"));
const UserLikedVideo = lazyPage(() => import("../../components/Pages/Dashboard/User/UserLikedVideo.jsx"));
const RecordedVideos = lazyPage(() => import("../../components/Pages/Dashboard/Admin/RecordedVideos.jsx"));
const DetailedAnalytics = lazyPage(() => import("../../components/Pages/Dashboard/Admin/DetailedAnalytics.jsx"));
const PointsManagement = lazyPage(() => import("../../components/Pages/Dashboard/Admin/PointsManagement.jsx"));
const SiteSettings = lazyPage(() => import("../../components/Pages/Dashboard/Admin/SiteSettings.jsx"));
const AdminSurveyManagement = lazyPage(() => import("../../components/Pages/Dashboard/Admin/AdminSurveyManagement.jsx"));
const UserFeedbackHistory = lazyPage(() => import("../../components/Pages/Dashboard/User/UserFeedbackHistory.jsx"));
const NotificationCenter = lazyPage(() => import("../../components/Pages/Dashboard/NotificationCenter.jsx"));
const NotificationSettings = lazyPage(() => import("../../components/Pages/Dashboard/NotificationSettings.jsx"));
const CompanyUploadRequests = lazyPage(() => import("../../components/Pages/Dashboard/Company/UploadRequests.jsx"));
const NewUploadRequest = lazyPage(() => import("../../components/Pages/Dashboard/Company/NewUploadRequest.jsx"));
const UploadRequestDetail = lazyPage(() => import("../../components/Pages/Dashboard/Company/UploadRequestDetail.jsx"));
const CompanyAnalytics = lazyPage(() => import("../../components/Pages/Dashboard/Company/CompanyAnalytics.jsx"));
const AdminUploadRequestManagement = lazyPage(() => import("../../components/Pages/Dashboard/Admin/AdminUploadRequests.jsx"));
const UserManagement = lazyPage(() => import("../../components/Pages/Dashboard/Admin/UserManagement.jsx"));

const router = createBrowserRouter(
  [
    {
      path: "/",
      element: <App />,
    children: [
      {
        path: "/",
        element: <Home />,
      },
      {
        path: "/login",
        element: <Login />,
      },
      {
        path: "/signup",
        element: <Signup />,
      },
      {
        path: "/forgetpassword",
        element: <ForgetPassword />,
      },
      {
        path: "/about",
        element: <About />,
      },
      {
        path: "/contact",
        element: <About />,
      },
      {
        path: "/privacy",
        element: <About />,
      },
      {
        path: "/terms",
        element: <About />,
      },
      {
        path: "/profile",
        element: <PrivateRoute><Profile /></PrivateRoute>,
      },
      {
        path: "/devices",
        element: <PrivateRoute><DeviceManager /></PrivateRoute>,
      },
      {
        path: "/video/:id", 
        element: <VideoDetail />,
      },
      {
        path: "/videos",
        element: <PrivateRoute><Video /></PrivateRoute>,
      }

    ]
  },

  {
    path: "/dashboard",
    element: <PrivateRoute><DashboardLayout /></PrivateRoute>,
    children: [
      {
        path: "", 
        element: <Dashboard />
      },
  
      {
        path: "upload",
        element: <CompanyOrAdminRoute><UploadVideo /></CompanyOrAdminRoute>
      },
      {
        path: "videos",
        element: <AdminRoute><AdminVideos /></AdminRoute>
      },
      {
        path: "edit-video/:id",
        element: <AdminRoute><EditVideo /></AdminRoute>
      },
      {
        path: "role-management",
        element: <AdminRoute><AdminRoleManagement /></AdminRoute>
      },
      {
        path: "recorded-videos",
        element: <AdminRoute><RecordedVideos /></AdminRoute>
      },
      {
        path: "points",
        element: <AdminRoute><PointsManagement /></AdminRoute>
      },
      {
        path: "settings",
        element: <AdminRoute><SiteSettings /></AdminRoute>
      },
      {
        path: "survey",
        element: <AdminRoute><AdminSurveyManagement /></AdminRoute>
      },
      {
        path: "feedback",
        element: <Navigate to="/dashboard/survey" replace />
      },
      {
        path: "feedback/analytics",
        element: <Navigate to="/dashboard/survey" replace />
      },
      {
        path: "feedback/survey",
        element: <Navigate to="/dashboard/survey" replace />
      },
      {
        path: "my-feedback",
        element: <UserRoute><UserFeedbackHistory /></UserRoute>
      },
      {
        path: "upload-requests",
        element: <CompanyOrAdminRoute><CompanyUploadRequests /></CompanyOrAdminRoute>
      },
      {
        path: "upload-requests/new",
        element: <CompanyOrAdminRoute><NewUploadRequest /></CompanyOrAdminRoute>
      },
      {
        path: "upload-requests/:id",
        element: <CompanyOrAdminRoute><UploadRequestDetail /></CompanyOrAdminRoute>
      },
      {
        path: "company-analytics",
        element: <CompanyOrAdminRoute><CompanyAnalytics /></CompanyOrAdminRoute>
      },
      {
        path: "admin-upload-requests",
        element: <AdminRoute><AdminUploadRequestManagement /></AdminRoute>
      },
      {
        path: "company-management",
        element: <AdminRoute><UserManagement /></AdminRoute>
      },
      {
        path: "detailed-analytics",
        element: <PrivateRoute><DetailedAnalytics /></PrivateRoute>
      },
      {
        path: "analytics",
        element: <Navigate to="detailed-analytics" replace />
      },
      {
        path: "liked-videos",
        element: <UserRoute><UserLikedVideo /></UserRoute>,
      },
      {
        path: "history",
        element: <UserRoute><UserWatchHistory /></UserRoute>,
      },
      {
        path: "notifications",
        element: <PrivateRoute><NotificationCenter /></PrivateRoute>,
      },
      {
        path: "notification-settings",
        element: <PrivateRoute><NotificationSettings /></PrivateRoute>,
      },
      {
        path: "*",
        element: <Navigate to="/dashboard" replace />
      },
    ]
  }
], {
  future: {
    v7_startTransition: true,
    v7_relativeSplatPath: true,
  },
});

export default router;
