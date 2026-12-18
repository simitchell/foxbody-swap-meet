import { useEffect, useRef, useState } from "react";
import { Nav, NavLeft, NavRight, HamburgerButton } from "./StyleNav";
import Button from "@mui/material/Button";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { LogoSVGSmall } from "../../../public/FoxBodySwapMeetLogoSmall";
import { useAuth } from "../../AuthContext";


export default function MainNav() {
  const { isAuth, username } = useAuth();
  const [search, setSearch] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const navigate = useNavigate();
  const { pathname, search: query } = useLocation();

  // The navbar lives in the root layout, so it stays mounted (and keeps
  // menuOpen) while the page below it changes. Close the phone menu whenever
  // the URL changes, however that happened: a menu link, the logo, a search,
  // Back/Forward, or a redirect like RequireAuth's.
  useEffect(() => {
    setMenuOpen(false);
  }, [pathname, query]);

  // While the menu is open, Escape or a tap anywhere outside the navbar closes
  // it. The listeners only exist while it's open: the cleanup function runs
  // when menuOpen changes (or the navbar unmounts) and removes them, so a
  // closed menu leaves nothing listening on the whole page.
  const navRef = useRef(null);
  const toggleRef = useRef(null);
  useEffect(() => {
    if (!menuOpen) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setMenuOpen(false);
        // Put keyboard focus back on the button that opened the menu, so it
        // isn't left on a link that just disappeared.
        toggleRef.current?.focus();
      }
    };
    // Taps inside the navbar (the menu itself, the hamburger button) are left
    // to their own handlers.
    const onPointerDown = (e) => {
      if (!navRef.current?.contains(e.target)) setMenuOpen(false);
    };
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [menuOpen]);

  // Always a fresh search: this is the quick, broad tool, so it starts from
  // everything rather than narrowing whatever filters happen to be on. The
  // sidebar is there for narrowing.
  const runSearch = () => {
    const term = search.trim();
    navigate(term ? `/browse?${new URLSearchParams({ q: term })}` : "/browse");
    setSearch("");
  };

  return (
    <Nav ref={navRef}>
      <NavLeft>
        <div className="navCompanyName">
          <Link to="/">{LogoSVGSmall}</Link>
        </div>
        <div className="searchBar">
          <input
            type="search"
            placeholder="Search Listings"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") runSearch();
            }}
          />
          <Button
            variant="contained"
            size="small"
            type="button"
            onClick={runSearch}
          >
            Search
          </Button>
        </div>
      </NavLeft>
      {/* aria-expanded tells screen readers whether the menu is open
          ("Toggle navigation, button, collapsed"); aria-controls points at
          the menu it opens. */}
      <HamburgerButton
        ref={toggleRef}
        type="button"
        aria-label="Toggle navigation"
        aria-expanded={menuOpen}
        aria-controls="main-nav-menu"
        onClick={() => setMenuOpen((prev) => !prev)}
      >
        {menuOpen ? "✕" : "☰"}
      </HamburgerButton>
      <NavRight id="main-nav-menu" $open={menuOpen}>
        {/* Tapping the page you're already on doesn't change the URL, so the
            effect above never runs. One handler on the list catches clicks
            from any link inside it, including links added later. On desktop
            menuOpen is already false, so this changes nothing there. */}
        <ul
          onClick={(e) => {
            if (e.target.closest("a")) setMenuOpen(false);
          }}
        >
          <li>
            <Link to="/browse">Browse</Link>
          </li>
          <li>
            <Link to="/aboutus">About Us</Link>
          </li>
          <li>
            <Link to="/howitworks">How It Works</Link>
          </li>
          {isAuth ? (
            <>
              <li>
                <Link to="/cart">Cart</Link>
              </li>
              <li>
                <Link to="/profile">{username}</Link>
              </li>
            </>
          ) : (
            <li>
              <Link to="/login">Log In or Register</Link>
            </li>
          )}
          {isAuth ? (
            <>
              <li>
                <Link to="/logout">Logout</Link>
              </li>
            </>
          ) : null}
        </ul>
      </NavRight>
    </Nav>
  );
}
