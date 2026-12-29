"""Writes three made-up resumes as Word files for testing job matching.

The people are fictional. The hunt rules allow only your own or a made-up resume, and these also exercise the
redaction step: each carries an email, a phone number and links that must never reach the model or the portal.

    cd backend && uv run python ../eval/resumes/make_resumes.py
"""

from pathlib import Path

from docx import Document

HERE = Path(__file__).resolve().parent

RESUMES = {
    "asha_rao_backend_3y": [
        ("h", "Asha Rao"),
        (
            "p",
            "Backend Developer | Hyderabad | asha.rao@example.com | +91 90000 00001 | linkedin.com/in/asha-rao-example",
        ),
        ("h2", "Summary"),
        (
            "p",
            "Backend developer with 3 years of experience building Python services. Recently built and deployed a retrieval-augmented chatbot and an MCP server for internal tools. Looking for AI Engineer or Forward Deployed Engineer roles.",
        ),
        ("h2", "Experience"),
        ("p", "Software Engineer, Kaveri Logistics Tech, Hyderabad (Jul 2023 to present)"),
        ("b", "Built FastAPI services handling 2 million requests a day, backed by PostgreSQL and Redis."),
        (
            "b",
            "Built a RAG chatbot over 4,000 support documents with hybrid search; cut first-response time by 35%.",
        ),
        (
            "b",
            "Wrote an MCP server exposing shipment tools to an internal LLM agent, with an evaluation set of 60 questions.",
        ),
        ("p", "Associate Engineer, Brightpath Software, Pune (Jul 2022 to Jun 2023)"),
        ("b", "Maintained REST APIs in Python and Django; added CI with GitHub Actions and Docker."),
        ("h2", "Skills"),
        ("p", "Python, FastAPI, Django, PostgreSQL, Redis, Docker, AWS, LLM APIs, RAG, MCP, LangChain, Git"),
        ("h2", "Education"),
        ("p", "B.Tech, Computer Science, Osmania University, 2022"),
    ],
    "rohan_mehta_fresher_frontend": [
        ("h", "Rohan Mehta"),
        (
            "p",
            "Final-year student | Indore | rohan.mehta@example.com | 9000000002 | github.com/rohan-mehta-example",
        ),
        ("h2", "Objective"),
        (
            "p",
            "Final-year engineering student looking for a first role as a frontend developer or software engineer.",
        ),
        ("h2", "Projects"),
        ("b", "Campus events app: React and TypeScript front end with a Node.js API, used by 600 students."),
        ("b", "Movie recommender: a course project in Python with scikit-learn, deployed on Render."),
        ("h2", "Internship"),
        (
            "p",
            "Web Development Intern, Pixelcraft Studio (May 2026 to Jul 2026): built responsive pages in React and Tailwind CSS.",
        ),
        ("h2", "Skills"),
        ("p", "JavaScript, TypeScript, React, HTML, CSS, Tailwind CSS, Node.js, Git, basic Python"),
        ("h2", "Education"),
        ("p", "B.Tech, Information Technology, expected 2027. CGPA 8.1"),
    ],
    "meera_iyer_senior_data_scientist": [
        ("h", "Dr. Meera Iyer"),
        (
            "p",
            "Lead Data Scientist | Bengaluru | meera.iyer@example.com | +91-90000-00003 | https://meera-iyer.example.com",
        ),
        ("h2", "Profile"),
        (
            "p",
            "Data scientist with 9 years of experience in forecasting, experimentation and credit risk. Leads a team of six. Interested in lead data science and machine learning roles.",
        ),
        ("h2", "Experience"),
        ("p", "Lead Data Scientist, Northwind Finance, Bengaluru (2021 to present)"),
        (
            "b",
            "Leads a team of six building credit-risk and collections models; reduced default rate by 1.4 points.",
        ),
        ("b", "Set up an experimentation platform and the model monitoring stack on MLflow and Airflow."),
        ("p", "Senior Data Scientist, Lumen Retail Analytics (2017 to 2021)"),
        ("b", "Demand forecasting for 12,000 products with gradient boosting and hierarchical time series."),
        ("h2", "Skills"),
        (
            "p",
            "Python, SQL, statistics, forecasting, XGBoost, PyTorch, MLflow, Airflow, A/B testing, stakeholder management",
        ),
        ("h2", "Education"),
        ("p", "PhD, Statistics, Indian Statistical Institute, 2017"),
    ],
}


def main() -> None:
    for name, blocks in RESUMES.items():
        doc = Document()
        for kind, text in blocks:
            if kind == "h":
                doc.add_heading(text, level=0)
            elif kind == "h2":
                doc.add_heading(text, level=1)
            elif kind == "b":
                doc.add_paragraph(text, style="List Bullet")
            else:
                doc.add_paragraph(text)
        doc.save(HERE / f"{name}.docx")
        print("wrote", f"{name}.docx")


if __name__ == "__main__":
    main()
