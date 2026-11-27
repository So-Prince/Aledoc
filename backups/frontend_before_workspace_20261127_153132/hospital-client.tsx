
"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

type User = {
  name: string;
  email: string;
  role: string;
};

type Hospital = {
  id: number;
  name: string;
  area: string;
  membership_role: string;
};

type Notification = {
  id: number;
  hospital_id: number | null;
  event_type: string;
  title: string;
  message: string;
  resource_type: string | null;
  resource_id: number | null;
  is_read: boolean;
  created_at: string;
};

type Section = "overview" | "notifications";

type Props = {
  user: User;
  hospitals: Hospital[];
};

export default function HospitalClient({
  user,
  hospitals,
}: Props) {
  const router = useRouter();

  const [selectedHospitalId, setSelectedHospitalId] = useState(
    hospitals[0]?.id ?? 0,
  );
  const [section, setSection] = useState<Section>("overview");
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [loadingNotifications, setLoadingNotifications] = useState(false);
  const [notificationError, setNotificationError] = useState("");
  const [actionMessage, setActionMessage] = useState("");

  const selectedHospital = hospitals.find(
    (hospital) => hospital.id === selectedHospitalId,
  );

  const loadNotifications = useCallback(async () => {
    setLoadingNotifications(true);
    setNotificationError("");

    try {
      const response = await fetch("/api/notifications/me", {
        method: "GET",
        cache: "no-store",
      });

      if (response.status === 401) {
        router.replace("/login?session=expired");
        return;
      }

      if (!response.ok) {
        throw new Error("Unable to load notifications.");
      }

      const data: unknown = await response.json();

      if (!Array.isArray(data)) {
        throw new Error("The notification service returned an invalid response.");
      }

      setNotifications(data as Notification[]);
    } catch (error) {
      setNotificationError(
        error instanceof Error
          ? error.message
          : "An unexpected error occurred.",
      );
    } finally {
      setLoadingNotifications(false);
    }
  }, [router]);

  useEffect(() => {
  let cancelled = false;

  async function initialLoad() {
    try {
      const response = await fetch("/api/notifications/me", {
        method: "GET",
        cache: "no-store",
      });

      if (cancelled) return;

      if (response.status === 401) {
        router.replace("/login?session=expired");
        return;
      }

      if (!response.ok) {
        throw new Error("Unable to load notifications.");
      }

      const data: unknown = await response.json();

      if (cancelled) return;

      if (!Array.isArray(data)) {
        throw new Error(
          "The notification service returned an invalid response.",
        );
      }

      setNotifications(data as Notification[]);
      setNotificationError("");
    } catch (error) {
      if (!cancelled) {
        setNotificationError(
          error instanceof Error
            ? error.message
            : "An unexpected error occurred.",
        );
      }
    }
  }

  void initialLoad();

  return () => {
    cancelled = true;
  };
}, [router]);

  async function markAsRead(notificationId: number) {
    setActionMessage("");

    try {
      const response = await fetch(
        `/api/notifications/${notificationId}/read`,
        { method: "PATCH" },
      );

      if (response.status === 401) {
        router.replace("/login?session=expired");
        return;
      }

      if (!response.ok) {
        throw new Error("Could not mark this notification as read.");
      }

      setNotifications((current) =>
        current.map((item) =>
          item.id === notificationId
            ? { ...item, is_read: true }
            : item,
        ),
      );
    } catch (error) {
      setActionMessage(
        error instanceof Error
          ? error.message
          : "An unexpected error occurred.",
      );
    }
  }

  async function markAllAsRead() {
    setActionMessage("");

    try {
      const response = await fetch("/api/notifications/read-all", {
        method: "PATCH",
      });

      if (response.status === 401) {
        router.replace("/login?session=expired");
        return;
      }

      if (!response.ok) {
        throw new Error("Could not mark notifications as read.");
      }

      setNotifications((current) =>
        current.map((item) => ({ ...item, is_read: true })),
      );

      setActionMessage("Your notifications have been marked as read.");
    } catch (error) {
      setActionMessage(
        error instanceof Error
          ? error.message
          : "An unexpected error occurred.",
      );
    }
  }

  async function logout() {
    try {
      await fetch("/api/auth/logout", { method: "POST" });
    } finally {
      router.replace("/login");
      router.refresh();
    }
  }

  const unreadCount = notifications.filter(
    (notification) => !notification.is_read,
  ).length;

  const hospitalNotifications = notifications.filter(
    (notification) =>
      notification.hospital_id === null ||
      notification.hospital_id === selectedHospitalId,
  );

  return (
    <main className="hospital-workspace">
      <aside className="hospital-sidebar">
        <div className="hospital-brand">
          <span className="hospital-brand-mark">A</span>
          <div>
            <strong>AleDoc</strong>
            <small>Hospital workspace</small>
          </div>
        </div>

        <nav className="hospital-navigation" aria-label="Hospital navigation">
          <button
            type="button"
            className={section === "overview" ? "active" : ""}
            onClick={() => setSection("overview")}
          >
            Overview
          </button>

          <button
            type="button"
            className={section === "notifications" ? "active" : ""}
            onClick={() => setSection("notifications")}
          >
            Notifications
            {unreadCount > 0 && (
              <span className="hospital-nav-count">{unreadCount}</span>
            )}
          </button>
        </nav>

        <div className="hospital-sidebar-bottom">
          <p className="hospital-user-name">{user.name}</p>
          <p className="hospital-user-email">{user.email}</p>
          <button
            type="button"
            className="hospital-logout-button"
            onClick={logout}
          >
            Sign out
          </button>
        </div>
      </aside>

      <section className="hospital-main">
        <header className="hospital-topbar">
          <div>
            <p className="hospital-eyebrow">STAFF PORTAL</p>
            <h1>
              {section === "overview" ? "Hospital overview" : "Notifications"}
            </h1>
          </div>

          <div className="hospital-selector">
            <label htmlFor="hospital-select">Active hospital</label>
            <select
              id="hospital-select"
              value={selectedHospitalId}
              onChange={(event) =>
                setSelectedHospitalId(Number(event.target.value))
              }
            >
              {hospitals.map((hospital) => (
                <option key={hospital.id} value={hospital.id}>
                  {hospital.name}
                </option>
              ))}
            </select>
          </div>
        </header>

        {section === "overview" && selectedHospital && (
          <div className="hospital-content">
            <div className="hospital-welcome-card">
              <p className="hospital-eyebrow">YOUR CURRENT WORKSPACE</p>
              <h2>{selectedHospital.name}</h2>
              <p>{selectedHospital.area}</p>
              <div className="hospital-membership">
                Your membership role:{" "}
                <strong>{selectedHospital.membership_role.replaceAll("_", " ")}</strong>
              </div>
            </div>

            <div className="hospital-section-heading">
              <h2>Workspace</h2>
              <p>
                Your access is determined by your active membership and
                permissions at this hospital.
              </p>
            </div>

            <div className="hospital-feature-grid">
              <article className="hospital-feature-card">
                <h3>Patient management</h3>
                <p>
                  Patient registration and hospital linking will be added
                  after the patient API response is verified.
                </p>
              </article>

              <article className="hospital-feature-card">
                <h3>Referrals</h3>
                <p>
                  Incoming and outgoing referral workflows will be connected
                  in the next implementation stage.
                </p>
              </article>

              <article className="hospital-feature-card">
                <h3>Departments</h3>
                <p>
                  Department and staff management will be connected according
                  to your hospital role.
                </p>
              </article>

              <article className="hospital-feature-card">
                <h3>Notifications</h3>
                <p>
                  You have {unreadCount} unread notification
                  {unreadCount === 1 ? "" : "s"}.
                </p>
                <button
                  type="button"
                  onClick={() => setSection("notifications")}
                >
                  View notifications
                </button>
              </article>
            </div>
          </div>
        )}

        {section === "notifications" && (
          <div className="hospital-content">
            <div className="hospital-section-heading">
              <div>
                <h2>Notifications</h2>
                <p>
                  Notifications for this hospital and account-wide updates.
                </p>
              </div>

              <div className="hospital-notification-actions">
                <button
                  type="button"
                  onClick={() => void loadNotifications()}
                  disabled={loadingNotifications}
                >
                  Refresh
                </button>
                <button
                  type="button"
                  onClick={() => void markAllAsRead()}
                  disabled={unreadCount === 0}
                >
                  Mark all as read
                </button>
              </div>
            </div>

            {notificationError && (
              <p className="hospital-error" role="alert">
                {notificationError}
              </p>
            )}

            {actionMessage && (
              <p className="hospital-action-message" role="status">
                {actionMessage}
              </p>
            )}

            {loadingNotifications ? (
              <p>Loading notifications...</p>
            ) : hospitalNotifications.length === 0 ? (
              <div className="hospital-empty-state">
                <h3>No notifications yet</h3>
                <p>
                  New updates related to your account and hospital
                  memberships will appear here.
                </p>
              </div>
            ) : (
              <div className="hospital-notification-list">
                {hospitalNotifications.map((notification) => (
                  <article
                    key={notification.id}
                    className={`hospital-notification-card ${
                      notification.is_read ? "read" : "unread"
                    }`}
                  >
                    <div className="hospital-notification-heading">
                      <h3>{notification.title}</h3>
                      {!notification.is_read && (
                        <span className="hospital-unread-label">Unread</span>
                      )}
                    </div>

                    <p>{notification.message}</p>

                    <small>
                      {new Date(notification.created_at).toLocaleString()}
                    </small>

                    {!notification.is_read && (
                      <button
                        type="button"
                        onClick={() => void markAsRead(notification.id)}
                      >
                        Mark as read
                      </button>
                    )}
                  </article>
                ))}
              </div>
            )}
          </div>
        )}
      </section>
    </main>
  );
}
