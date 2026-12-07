"""Two intake stages followed by a ranked Kairo call queue."""

import queue
import re
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from intake import read_resume, run_queue, suggest_contact
from kairo import prepare, rank_resumes
from settings import load_local_keys


class KairoIntake(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Kairo | Screening Intake")
        self.geometry("940x640")
        self.pages = ttk.Notebook(self)
        self.pages.pack(fill="both", expand=True, padx=16, pady=16)
        self.job = ttk.Frame(self.pages, padding=16)
        self.candidates = ttk.Frame(self.pages, padding=16)
        self.results = ttk.Frame(self.pages, padding=16)
        self.pages.add(self.job, text="1. Job description")
        self.pages.add(self.candidates, text="2. Candidate PDFs", state="disabled")
        self.pages.add(self.results, text="3. Ranked calls", state="disabled")
        self.rows = {}
        self.events = queue.SimpleQueue()

        self.title_field = self.field(self.job, "Job title")
        ttk.Label(self.job, text="Job description").pack(anchor="w")
        self.description = tk.Text(self.job, height=6, wrap="word")
        self.description.pack(fill="x", pady=(2, 12))
        self.criteria = self.field(self.job, "Job criteria · separate criteria with commas; use | for synonyms")
        self.interview_count = self.field(self.job, "Candidates to interview in the initial screening round")
        timing = ttk.Frame(self.job)
        timing.pack(fill="x")
        start = ttk.Frame(timing)
        start.pack(side="left", fill="x", expand=True, padx=(0, 12))
        notice = ttk.Frame(timing)
        notice.pack(side="left", fill="x", expand=True)
        self.onboarding_days = self.field(start, "Target days to onboard (optional)")
        self.notice_days = self.field(notice, "Preferred maximum notice days (optional)")
        self.buyout_policy = ttk.Combobox(
            self.job, state="readonly",
            values=("Recruiter review required", "May consider supporting buyout", "No employer-funded buyout"),
        )
        ttk.Label(self.job, text="Hiring team's notice buyout policy").pack(anchor="w")
        self.buyout_policy.current(0)
        self.buyout_policy.pack(fill="x", pady=(2, 12))
        ttk.Button(self.job, text="Continue to candidate PDFs", command=self.next_stage).pack(anchor="w")

        uploads = ttk.Frame(self.candidates)
        uploads.pack(fill="x", pady=(0, 12))
        ttk.Button(uploads, text="Upload résumé PDFs", command=self.upload).pack(side="left")
        self.submission_count = ttk.Label(uploads, text="0 résumés imported")
        self.submission_count.pack(side="left", padx=12)
        self.table = self.tree(self.candidates, ("Name", "Phone", "Résumé PDF"))
        self.table.bind("<<TreeviewSelect>>", self.load_contact)
        self.name = self.field(self.candidates, "Candidate name")
        self.phone = self.field(self.candidates, "Phone with country code")
        controls = ttk.Frame(self.candidates)
        controls.pack(fill="x")
        ttk.Button(controls, text="Save contact", command=self.save_contact).pack(side="left")
        ttk.Button(controls, text="Remove selected", command=self.remove).pack(side="left", padx=8)
        ttk.Button(controls, text="Rank all résumés", command=self.rank).pack(side="right")

        self.ranked_table = self.tree(self.results, ("Rank", "Name", "Criteria matched", "Call status"))
        controls = ttk.Frame(self.results)
        controls.pack(fill="x", pady=12)
        self.export_button = ttk.Button(controls, text="Export interview queue CSV", command=self.export)
        self.export_button.pack(side="left")
        self.call_button = ttk.Button(controls, text="Start calls in rank order", command=self.call)
        self.call_button.pack(side="right")
        self.status = ttk.Label(self.results, text="", wraplength=840)
        self.status.pack(anchor="w")
        self.pages.bind("<<NotebookTabChanged>>", self.invalidate_ranking)
        self.after_idle(self.focus_job_title)

    def focus_job_title(self):
        self.lift()
        self.title_field.focus_force()

    def invalidate_ranking(self, _event):
        if self.pages.select() != str(self.results):
            self.pages.tab(self.results, state="disabled")

    @staticmethod
    def field(parent, label):
        ttk.Label(parent, text=label).pack(anchor="w")
        entry = ttk.Entry(parent)
        entry.pack(fill="x", pady=(2, 12))
        return entry

    @staticmethod
    def tree(parent, columns):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        table = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse", height=8)
        for col in columns:
            table.heading(col, text=col)
            table.column(col, width=120 if col != "Call status" else 300)
        bar = ttk.Scrollbar(frame, command=table.yview)
        table.configure(yscrollcommand=bar.set)
        table.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        return table

    def job_data(self):
        title = self.title_field.get().strip()
        description = self.description.get("1.0", "end").strip()
        terms = [[term.strip() for term in group.split("|")] for group in self.criteria.get().split(",")]
        if not title or not description or any(not term for group in terms for term in group):
            raise ValueError("Enter a job title, job description and at least one screening criterion.")
        count = self.interview_count.get().strip()
        if not re.fullmatch(r"[0-9]+", count) or int(count) < 1:
            raise ValueError("Enter a positive whole number of candidates to interview.")
        timing = {}
        for key, field, label in (
            ("onboarding_days", self.onboarding_days, "Target days to onboard"),
            ("notice_days", self.notice_days, "Preferred maximum notice days"),
        ):
            value = field.get().strip()
            if value:
                if not re.fullmatch(r"[0-9]{1,4}", value):
                    raise ValueError(f"{label} must be a whole number between 0 and 9999.")
                timing[key] = int(value)
        timing["buyout_policy"] = self.buyout_policy.get()
        return {"job_title": title, "job_description": description, "interview_count": int(count),
                "screening_requirements": timing,
                "criteria": [{"id": group[0], "terms": group} for group in terms]}

    def next_stage(self):
        try:
            self.job_data()
        except ValueError as error:
            messagebox.showerror("Job description", str(error), parent=self)
            return
        self.pages.tab(self.candidates, state="normal")
        self.pages.select(self.candidates)

    def upload(self):
        paths = filedialog.askopenfilenames(parent=self, filetypes=[("PDF résumé", "*.pdf")])
        errors = []
        known = {row["path"] for row in self.rows.values()}
        for filename in paths:
            path = Path(filename).resolve()
            if path in known:
                continue
            try:
                resume = read_resume(path)
            except Exception as error:
                errors.append(f"{path.name}: {error}")
                continue
            name, phone = suggest_contact(resume)
            key = self.table.insert("", "end", values=(name, phone, path.name))
            self.rows[key] = {"reference_id": key, "candidate_name": name, "mobile_number": phone,
                              "resume_text": resume, "path": path}
        if errors:
            messagebox.showerror("Some PDFs could not be imported", "\n".join(errors), parent=self)
        self.update_submission_count()

    def update_submission_count(self):
        self.submission_count.configure(text=f"Résumés imported: {len(self.rows)}")

    def load_contact(self, _event=None):
        selected = self.table.selection()
        if selected:
            row = self.rows[selected[0]]
            for entry, key in [(self.name, "candidate_name"), (self.phone, "mobile_number")]:
                entry.delete(0, "end")
                entry.insert(0, row[key])

    def save_contact(self):
        selected = self.table.selection()
        if selected:
            key = selected[0]
            row = self.rows[key]
            row["candidate_name"] = self.name.get().strip()
            row["mobile_number"] = self.phone.get().strip()
            self.table.item(key, values=(row["candidate_name"], row["mobile_number"], row["path"].name))

    def remove(self):
        for key in self.table.selection():
            del self.rows[key]
            self.table.delete(key)
        self.update_submission_count()

    def rank(self):
        self.save_contact()
        try:
            config = self.job_data()
            if not self.rows:
                raise ValueError("Upload at least one PDF résumé.")
            count = config["interview_count"]
            if count > len(self.rows):
                raise ValueError(f"You requested {count} interviews but imported {len(self.rows)} résumés. "
                                 "Upload more résumés or lower the interview count.")
            numbers = set()
            for row in self.rows.values():
                number = row["mobile_number"]
                if not row["candidate_name"] or not re.fullmatch(r"\+[1-9]\d{7,14}", number):
                    raise ValueError(f"{row['path'].name}: enter a name and an international phone number.")
                if number in numbers:
                    raise ValueError("Each candidate must have a distinct phone number.")
                numbers.add(number)
            config["candidates"] = [dict(row) for row in self.rows.values()]
            self.ranked = rank_resumes(config)
            self.interview_queue = self.ranked[:count]
            selected = {row["reference_id"] for row in self.interview_queue}
            self.config_data = {
                **config,
                "candidates": [row for row in config["candidates"] if row["reference_id"] in selected],
            }
        except ValueError as error:
            messagebox.showerror("Review candidate details", str(error), parent=self)
            return
        self.ranked_table.delete(*self.ranked_table.get_children())
        for position, row in enumerate(self.ranked, 1):
            key = row["reference_id"]
            matched = ", ".join(label for label, terms in row["resume_matches"].items() if terms)
            call_status = "Queued for screening" if position <= count else "Outside interview cutoff"
            self.ranked_table.insert("", "end", iid=key,
                                     values=(position, self.rows[key]["candidate_name"], matched, call_status))
        self.pages.tab(self.results, state="normal")
        self.pages.select(self.results)
        self.status.configure(text=f"{len(self.ranked)} résumés ranked · {count} selected for interviews")

    def export(self):
        directory = filedialog.askdirectory(parent=self)
        if directory:
            try:
                prepare(self.config_data, Path(directory))
            except OSError as error:
                messagebox.showerror("CSV export", str(error), parent=self)
                return
            self.status.configure(text=f"Saved {Path(directory) / 'bolna-batch.csv'}")

    def call(self):
        if not messagebox.askyesno("Start outbound interviews",
                                   f"Send the job description, phone numbers and résumé text to Bolna "
                                   f"and call the top {len(self.interview_queue)} candidates "
                                   "in rank order?", parent=self):
            return
        self.call_button.configure(state="disabled")
        self.pages.tab(self.job, state="disabled")
        self.pages.tab(self.candidates, state="disabled")
        self.status.configure(text="Checking call queue…")
        threading.Thread(target=self.call_worker, daemon=True).start()
        self.after(100, self.check_events)

    def call_worker(self):
        try:
            run_queue(self.config_data, self.interview_queue,
                      lambda key, status: self.events.put((key, status)))
        except Exception as error:
            self.events.put((None, str(error)))
        else:
            self.events.put((None, "Call queue finished. Review interview records in Bolna Call History."))

    def check_events(self):
        while not self.events.empty():
            key, status = self.events.get_nowait()
            if key is None:
                self.status.configure(text=status)
                self.call_button.configure(state="normal")
                self.pages.tab(self.job, state="normal")
                self.pages.tab(self.candidates, state="normal")
                return
            self.ranked_table.set(key, "Call status", status)
        self.after(100, self.check_events)


if __name__ == "__main__":
    load_local_keys()
    KairoIntake().mainloop()
