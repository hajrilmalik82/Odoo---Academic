import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("campus_website_ui_tour", {
    url: "/web/login",
    steps: () => [
        {
            content: "Verify login form and fill email",
            trigger: 'form.oe_login_form input[name="login"]',
            run: "edit zz.ui.website@contoh.test",
        },
        {
            content: "Fill password",
            trigger: 'form.oe_login_form input[name="password"]',
            run: "edit zz-ui-password",
        },
        {
            content: "Submit login form",
            trigger: 'form.oe_login_form button[type="submit"]',
            run: "click",
            expectUnloadPage: true,
        },
        {
            content: "Verify Odoo webclient loaded cleanly",
            trigger: "body.o_web_client .o_main_navbar",
        },
    ],
});

registry.category("web_tour.tours").add("campus_website_portal_login_ui_tour", {
    url: "/web/login",
    steps: () => [
        {
            content: "Fill portal student login",
            trigger: 'form.oe_login_form input[name="login"]',
            run: "edit zz.ui.portal.web@contoh.test",
        },
        {
            content: "Fill portal student password",
            trigger: 'form.oe_login_form input[name="password"]',
            run: "edit zz-ui-password",
        },
        {
            content: "Submit login form",
            trigger: 'form.oe_login_form button[type="submit"]',
            run: "click",
            expectUnloadPage: true,
        },
        {
            content: "Verify portal home loaded cleanly",
            trigger: ".o_portal_my_home",
        },
    ],
});

registry.category("web_tour.tours").add("campus_website_homepage_ui_tour", {
    url: "/",
    steps: () => [
        {
            content: "Verify header renders",
            trigger: "header",
        },
        {
            content: "Verify Core guide tab is active on homepage",
            trigger: "#tab-core",
            run: "click",
        },
        {
            content: "Verify Core tab content pane is active",
            trigger: "#content-core.active",
        },
        {
            content: "Click HR & Staff tab on homepage",
            trigger: "#tab-employee",
            run: "click",
        },
        {
            content: "Verify HR & Staff tab pane becomes active",
            trigger: "#content-employee.active",
        },
        {
            content: "Click PMB Admission tab on homepage",
            trigger: "#tab-pmb",
            run: "click",
        },
        {
            content: "Verify PMB tab pane becomes active",
            trigger: "#content-pmb.active",
        },
        {
            content: "Click Student Portal tab on homepage",
            trigger: "#tab-portal",
            run: "click",
        },
        {
            content: "Verify Student Portal tab pane becomes active",
            trigger: "#content-portal.active",
        },
        {
            content: "Click Thesis & Graduation tab on homepage",
            trigger: "#tab-thesis",
            run: "click",
        },
        {
            content: "Verify Thesis tab pane becomes active",
            trigger: "#content-thesis.active",
        },
        {
            content: "Verify footer renders",
            trigger: "footer",
        },
    ],
});
