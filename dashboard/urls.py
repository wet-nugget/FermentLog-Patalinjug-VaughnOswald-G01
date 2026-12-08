from django.urls import path

from .views import AdminDashboardView, DashboardRedirectView, FermenterDashboardView, GuideView

urlpatterns = [
    path("", DashboardRedirectView.as_view(), name="dashboard"),
    path("guide/", GuideView.as_view(), name="guide"),
    path("dashboard/fermenter/", FermenterDashboardView.as_view(), name="fermenter_dashboard"),
    path("dashboard/admin/", AdminDashboardView.as_view(), name="admin_dashboard"),
    path("admin-panel/", AdminDashboardView.as_view(), name="admin_panel"),
]
