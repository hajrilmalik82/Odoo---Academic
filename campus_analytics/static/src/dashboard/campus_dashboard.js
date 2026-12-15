/** @odoo-module **/

import { Component, onWillStart, onWillUnmount, useEffect, useRef, useState } from "@odoo/owl";
import { loadBundle } from "@web/core/assets";
import { cookie } from "@web/core/browser/cookie";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

const PALETTE = [
    "#2563eb",
    "#0d9488",
    "#d97706",
    "#7c3aed",
    "#dc2626",
    "#059669",
    "#4f46e5",
    "#0284c7",
];

export class CampusAnalyticsDashboard extends Component {
    static template = "campus_analytics.Dashboard";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");

        this.state = useState({
            loading: true,
            data: null,
            academicYearId: null,
            facultyId: false,
            programId: false,
        });

        this.programChartRef = useRef("programChart");
        this.krsChartRef = useRef("krsChart");
        this.cgpaChartRef = useRef("cgpaChart");
        this.lecturerChartRef = useRef("lecturerChart");
        this.pmbChartRef = useRef("pmbChart");
        this.thesisChartRef = useRef("thesisChart");
        this.charts = {};

        onWillStart(async () => {
            await loadBundle("web.chartjs_lib");
            await this.loadData();
        });

        useEffect(
            () => {
                if (!this.state.loading && this.state.data) {
                    this.renderAllCharts();
                }
                return () => this.destroyCharts();
            },
            () => [this.state.loading, this.state.data]
        );

        onWillUnmount(() => {
            this.destroyCharts();
        });
    }

    async loadData() {
        this.state.loading = true;
        try {
            const payload = await this.orm.call(
                "campus.analytics.dashboard",
                "get_dashboard_data",
                [this.state.academicYearId, this.state.facultyId || false, this.state.programId || false]
            );
            this.state.data = payload;
            this.state.academicYearId = payload.filters.academic_year_id || false;
            this.state.facultyId = payload.filters.faculty_id || false;
            this.state.programId = payload.filters.program_id || false;
        } finally {
            this.state.loading = false;
        }
    }

    async onYearChange(ev) {
        const raw = ev.target.value;
        this.state.academicYearId = raw ? parseInt(raw, 10) : false;
        await this.loadData();
    }

    async onFacultyChange(ev) {
        const raw = ev.target.value;
        this.state.facultyId = raw ? parseInt(raw, 10) : false;
        this.state.programId = false;
        await this.loadData();
    }

    async onProgramChange(ev) {
        const raw = ev.target.value;
        this.state.programId = raw ? parseInt(raw, 10) : false;
        await this.loadData();
    }

    async onResetFilters() {
        this.state.academicYearId = false;
        this.state.facultyId = false;
        this.state.programId = false;
        await this.loadData();
    }

    async onRefresh() {
        await this.loadData();
    }

    destroyCharts() {
        for (const key of Object.keys(this.charts)) {
            if (this.charts[key]) {
                this.charts[key].destroy();
                delete this.charts[key];
            }
        }
    }

    _themeColors() {
        const isDark = cookie.get("color_scheme") === "dark";
        return {
            text: isDark ? "#e5e7eb" : "#374151",
            grid: isDark ? "rgba(255, 255, 255, 0.08)" : "rgba(17, 24, 39, 0.08)",
        };
    }

    _createChart(key, canvasRef, config) {
        const canvas = canvasRef.el;
        if (!canvas || typeof Chart === "undefined") {
            return;
        }
        if (this.charts[key]) {
            this.charts[key].destroy();
        }
        this.charts[key] = new Chart(canvas, config);
    }

    renderAllCharts() {
        this.destroyCharts();
        const data = this.state.data;
        if (!data) {
            return;
        }
        const theme = this._themeColors();

        // 1. Active Students by Study Program
        if (data.students.by_program.length) {
            this._createChart("program", this.programChartRef, {
                type: "bar",
                data: {
                    labels: data.students.by_program.map((r) => r.name),
                    datasets: [
                        {
                            label: _t("Active Students"),
                            data: data.students.by_program.map((r) => r.student_count),
                            backgroundColor: "#2563eb",
                            borderRadius: 6,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                    scales: {
                        x: { ticks: { color: theme.text }, grid: { display: false } },
                        y: {
                            beginAtZero: true,
                            ticks: { precision: 0, color: theme.text },
                            grid: { color: theme.grid },
                        },
                    },
                },
            });
        }

        // 2. KRS Workflow Distribution
        if (data.krs.total > 0) {
            this._createChart("krs", this.krsChartRef, {
                type: "doughnut",
                data: {
                    labels: data.krs.by_state.map((r) => r.label),
                    datasets: [
                        {
                            data: data.krs.by_state.map((r) => r.count),
                            backgroundColor: ["#64748b", "#2563eb", "#d97706", "#059669", "#0f766e", "#dc2626"],
                            borderWidth: 0,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: "62%",
                    plugins: {
                        legend: {
                            position: "bottom",
                            labels: { color: theme.text, boxWidth: 12, padding: 12 },
                        },
                    },
                },
            });
        }

        // 3. CGPA Distribution Bands
        if (data.students.graded_count > 0) {
            this._createChart("cgpa", this.cgpaChartRef, {
                type: "bar",
                data: {
                    labels: data.students.cgpa_bands.map((r) => r.label),
                    datasets: [
                        {
                            label: _t("Students"),
                            data: data.students.cgpa_bands.map((r) => r.count),
                            backgroundColor: ["#dc2626", "#d97706", "#2563eb", "#059669"],
                            borderRadius: 6,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                    scales: {
                        x: { ticks: { color: theme.text }, grid: { display: false } },
                        y: {
                            beginAtZero: true,
                            ticks: { precision: 0, color: theme.text },
                            grid: { color: theme.grid },
                        },
                    },
                },
            });
        }

        // 4. Lecturer Teaching Load (Horizontal Bar)
        if (data.schedules.lecturer_load.length) {
            this._createChart("lecturer", this.lecturerChartRef, {
                type: "bar",
                data: {
                    labels: data.schedules.lecturer_load.map((r) => r.name),
                    datasets: [
                        {
                            label: _t("Sections"),
                            data: data.schedules.lecturer_load.map((r) => r.section_count),
                            backgroundColor: "#7c3aed",
                            borderRadius: 6,
                        },
                    ],
                },
                options: {
                    indexAxis: "y",
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                    scales: {
                        x: {
                            beginAtZero: true,
                            ticks: { precision: 0, color: theme.text },
                            grid: { color: theme.grid },
                        },
                        y: { ticks: { color: theme.text }, grid: { display: false } },
                    },
                },
            });
        }

        // 5. Optional: PMB Admission Funnel
        if (data.pmb.installed && data.pmb.total > 0) {
            this._createChart("pmb", this.pmbChartRef, {
                type: "doughnut",
                data: {
                    labels: data.pmb.by_state.map((r) => r.label),
                    datasets: [
                        {
                            data: data.pmb.by_state.map((r) => r.count),
                            backgroundColor: PALETTE.slice(0, data.pmb.by_state.length),
                            borderWidth: 0,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: "60%",
                    plugins: {
                        legend: {
                            position: "bottom",
                            labels: { color: theme.text, boxWidth: 12, padding: 12 },
                        },
                    },
                },
            });
        }

        // 6. Optional: Thesis Progress by Stage
        if (data.thesis.installed && data.thesis.total > 0) {
            this._createChart("thesis", this.thesisChartRef, {
                type: "bar",
                data: {
                    labels: data.thesis.by_stage.map((r) => r.label),
                    datasets: [
                        {
                            label: _t("Theses"),
                            data: data.thesis.by_stage.map((r) => r.count),
                            backgroundColor: ["#2563eb", "#7c3aed", "#d97706", "#059669", "#64748b"],
                            borderRadius: 6,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                    scales: {
                        x: { ticks: { color: theme.text }, grid: { display: false } },
                        y: {
                            beginAtZero: true,
                            ticks: { precision: 0, color: theme.text },
                            grid: { color: theme.grid },
                        },
                    },
                },
            });
        }
    }

    _orgDomain(facultyField = "faculty_id", programField = "program_id") {
        const domain = [];
        if (this.state.facultyId) {
            domain.push([facultyField, "=", this.state.facultyId]);
        }
        if (this.state.programId) {
            domain.push([programField, "=", this.state.programId]);
        }
        return domain;
    }

    openStudents(extraDomain = []) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Students"),
            res_model: "res.partner",
            views: [[false, "list"], [false, "form"]],
            domain: [["is_student", "=", true], ...this._orgDomain(), ...extraDomain],
        });
    }

    openProbationStudents() {
        this.openStudents([["graded_credits", ">", 0], ["cgpa", "<", 2.0]]);
    }

    openKrs(extraDomain = []) {
        const domain = [...this._orgDomain(), ...extraDomain];
        if (this.state.academicYearId) {
            domain.push(["academic_year_id", "=", this.state.academicYearId]);
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Student KRS"),
            res_model: "academic.krs",
            views: [[false, "list"], [false, "form"]],
            domain,
        });
    }

    openSchedules(extraDomain = []) {
        const domain = [...extraDomain];
        if (this.state.academicYearId) {
            domain.push(["class_id.academic_year_id", "=", this.state.academicYearId]);
        }
        if (this.state.facultyId) {
            domain.push(["class_id.subject_id.faculty_id", "=", this.state.facultyId]);
        }
        if (this.state.programId) {
            domain.push(["class_id.subject_id.program_id", "=", this.state.programId]);
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Class Schedules"),
            res_model: "academic.class.schedule",
            views: [[false, "list"], [false, "form"]],
            domain,
        });
    }

    openAdmissions() {
        const domain = [...this._orgDomain()];
        if (this.state.academicYearId) {
            domain.push(["academic_year_id", "=", this.state.academicYearId]);
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Admissions (PMB)"),
            res_model: "campus.admission",
            views: [[false, "list"], [false, "form"]],
            domain,
        });
    }

    openTheses() {
        const domain = [...this._orgDomain()];
        if (this.state.academicYearId) {
            domain.push(["academic_year_id", "=", this.state.academicYearId]);
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Theses & Final Projects"),
            res_model: "campus.thesis",
            views: [[false, "list"], [false, "form"]],
            domain,
        });
    }
}

registry.category("actions").add("campus_analytics.dashboard", CampusAnalyticsDashboard);
