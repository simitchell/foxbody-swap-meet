import React from "react";
import ReactDOM from "react-dom/client";
import { createRoot } from "react-dom/client";
import { BrowserRouter as Router, Routes, Route } from "react-router-dom";
// import { AuthProvider } from "./AuthContext";
import { RouterProvider, createBrowserRouter } from "react-router-dom";
import "./index.css";

import AboutUs from "./routes/aboutus";
import Browse from "./routes/browse";
import Cart from "./routes/cart";
import DisplayListingDetail from "./routes/listingdetail";
import HomePage from "./routes/home";
import HowItWorks from "./routes/howitworks";
import Listing from "./routes/createlisting";
import Login from "./routes/login";
import LogoutPage from "./components/LogOut";
import Profile from "./routes/profile";
import Register from "./routes/register";
import RequireAuth from "./components/RequireAuth";
import Root from "./routes/root";
import SearchRedirect from "./routes/searchredirect";
import Footer from "./components/Footer/Footer";

const router = createBrowserRouter([
  {
    path: "/",
    element: <Root />,
    errorElement: <div>ERROR</div>,
    children: [
      {
        index: true,
        element: <HomePage />,
      },
      {
        path: "aboutus/",
        element: <AboutUs />,
      },
      {
        path: "browse/",
        element: <Browse />,
      },
      {
        path: "howitworks/",
        element: <HowItWorks />,
      },
      {
        path: "listingdetail/:id/",
        element: <DisplayListingDetail />,
      },
      {
        path: "login/",
        element: <Login />,
      },
      {
        path: "logout/",
        element: <LogoutPage />,
      },
      {
        path: "register/",
        element: <Register />,
      },
      {
        path: "search/",
        element: <SearchRedirect />,
      },
      {
        path: "search/:search",
        element: <SearchRedirect />,
      },
      // Signed-in pages. RequireAuth is a layout route with no path: it sends
      // signed-out visitors to /login, otherwise renders the matched page. Put
      // any new page that needs an account in this list.
      {
        element: <RequireAuth />,
        children: [
          { path: "cart/", element: <Cart /> },
          { path: "createlisting/", element: <Listing /> },
          { path: "profile/", element: <Profile /> },
        ],
      },
    ],
  },
]);

// const App = () => {
//   return (
//     <AuthProvider>
//       <Router>
//         <Routes>
//           <Route
//             path="/"
//             element={
//               <Root>
//                 <Route index element={<HomePage />} />
//                 <Route path="aboutus" element={<AboutUs />} />
//                 <Route path="cart" element={<Cart />} />
//                 <Route path="createlisting" element={<Listing />} />
//                 <Route path="editlisting/:id" element={<EditListing />} />
//                 <Route path="howitworks" element={<HowItWorks />} />
//                 <Route
//                   path="listingdetail/:id"
//                   element={<DisplayListingDetail />}
//                 />
//                 <Route path="login" element={<Login />} />
//                 <Route path="logout" element={<LogoutPage />} />
//                 <Route path="profile" element={<Profile />} />
//                 <Route path="register" element={<Register />} />
//               </Root>
//             }
//           />
//         </Routes>
//       </Router>
//     </AuthProvider>
//   );
// };

// Use createRoot and render
ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <RouterProvider router={router} />
  </React.StrictMode>
);
