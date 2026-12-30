import sys, os
sys.dont_write_bytecode = True

import time
import json
from datetime import datetime

try:
    from dotenv import load_dotenv
    # Try with override=True for newer versions, fallback for older
    try:
        load_dotenv(override=True)
    except TypeError:
        # Older versions don't support override parameter
        load_dotenv()
except ImportError:
    # If dotenv not available, use environment variables directly
    def load_dotenv(override=False):
        pass

# Lazy import pandas - only when needed
# import pandas as pd
import streamlit as st
# streamlit_modal is not actually used in the code, removing import
# from streamlit_modal import Modal

try:
    from langchain_core.messages import AIMessage, HumanMessage
except ImportError:
    # Fallback for older langchain versions
    try:
        from langchain.schema import AIMessage, HumanMessage
    except ImportError:
        # If both fail, create minimal message classes
        class AIMessage:
            def __init__(self, content=""):
                self.content = content
        class HumanMessage:
            def __init__(self, content=""):
                self.content = content

# Lazy imports - only load heavy packages when needed
# These will be imported inside functions that need them
# from langchain_community.vectorstores import FAISS
# from langchain_community.vectorstores.faiss import DistanceStrategy

# from llm_agent import ChatBot
# from ingest_data import ingest
# from retriever import SelfQueryRetriever
# import chatbot_verbosity as chatbot_verbosity

# Page config MUST be first Streamlit command
st.set_page_config(
    page_title="AI Resume Screener Pro",
    page_icon="🎯",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Load environment variables (dotenv is optional)
# Try with override=True for newer versions, fallback for older
try:
    load_dotenv(override=True)
except TypeError:
    # Older versions don't support override parameter
    load_dotenv()

DATA_PATH = os.getenv("DATA_PATH", "data/main-data/synthetic-resumes.csv")
FAISS_PATH = os.getenv("FAISS_PATH", "vectorstore")
# Embeddings are computed by OpenAI with the *user's* key. Running a local model
# (sentence-transformers/PyTorch) needs >512 MB RAM and minutes of CPU per upload,
# which crashes small instances such as Render's free plan. text-embedding-3-small
# costs the user roughly $0.01 per 1,000 resumes. Deliberately not read from the
# old EMBEDDING_MODEL env var, which may still hold a sentence-transformers name.
EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_BATCH = 100           # chunks per API request (stays far below request token limits)
EMBEDDING_DIMENSIONS = 512      # 1/3 of the default 1536: ~3x less RAM per upload, little loss in retrieval quality
# ---------------------------------------------------------------------------
# Abuse / cost limits. The app is public, so every limit below protects the
# operator's hosting bill (CPU/RAM) and users' own OpenAI spend.
# ---------------------------------------------------------------------------
MAX_UPLOAD_MB = 5               # keep in sync with .streamlit/config.toml
MAX_RESUMES = 2000              # rows indexed per upload
MAX_RESUME_CHARS = 20_000       # characters kept per resume
MAX_QUERY_CHARS = 4_000         # characters per chat query
MAX_QUERIES_PER_SESSION = 30
MAX_UPLOADS_PER_SESSION = 5
QUERY_COOLDOWN_SECONDS = 5
MAX_CONCURRENT_INDEX_JOBS = 2   # across ALL users; bounds RAM used by in-flight uploads
ALLOWED_MODELS = ["gpt-4o-mini", "gpt-4.1-mini", "gpt-4.1-nano", "gpt-4o", "gpt-3.5-turbo"]

import logging
logger = logging.getLogger("resume_screener")

# NOTE: The app never ships with an operator-owned OpenAI key.
# Each user supplies their own key in the sidebar; it lives only in their
# Streamlit session (memory) and is never written to disk or logged.

# Custom CSS for modern UI
st.markdown("""
<style>
    /* Main styling */
    .main {
        padding: 2rem 1rem;
    }
    
    /* Header styling */
    .header-container {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        padding: 2rem;
        border-radius: 10px;
        margin-bottom: 2rem;
        color: white;
        box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
    }
    
    .header-title {
        font-size: 2.5rem;
        font-weight: 700;
        margin-bottom: 0.5rem;
    }
    
    .header-subtitle {
        font-size: 1.1rem;
        opacity: 0.9;
    }
    
    /* Stats cards */
    .stats-container {
        display: flex;
        gap: 1rem;
        margin-bottom: 2rem;
    }
    
    .stat-card {
        background: white;
        padding: 1.5rem;
        border-radius: 10px;
        box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
        flex: 1;
        border-left: 4px solid #667eea;
    }
    
    .stat-value {
        font-size: 2rem;
        font-weight: 700;
        color: #667eea;
    }
    
    .stat-label {
        font-size: 0.9rem;
        color: #666;
        margin-top: 0.5rem;
    }
    
    /* Chat message styling */
    .stChatMessage {
        padding: 1rem;
        border-radius: 10px;
        margin-bottom: 1rem;
    }
    
    /* Button styling */
    .stButton > button {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        color: white;
        border: none;
        border-radius: 5px;
        padding: 0.5rem 1.5rem;
        font-weight: 600;
        transition: all 0.3s;
    }
    
    .stButton > button:hover {
        transform: translateY(-2px);
        box-shadow: 0 4px 8px rgba(0, 0, 0, 0.2);
    }
    
    /* Sidebar styling */
    .sidebar .sidebar-content {
        background: #f8f9fa;
    }
    
    /* Info boxes */
    .info-box {
        background: #e3f2fd;
        padding: 1rem;
        border-radius: 5px;
        border-left: 4px solid #2196f3;
        margin: 1rem 0;
    }
    
    /* Success message */
    .success-box {
        background: #e8f5e9;
        padding: 1rem;
        border-radius: 5px;
        border-left: 4px solid #4caf50;
        margin: 1rem 0;
    }
</style>
""", unsafe_allow_html=True)

# Welcome message
welcome_message = """
### 🎯 Welcome to AI Resume Screener Pro

**An intelligent RAG-powered system for efficient candidate screening**

This advanced system uses Retrieval-Augmented Generation (RAG) to help you find the best candidates from thousands of resumes. 

#### 🚀 Quick Start

1. **Add your OpenAI API key** in the sidebar 🔑
2. **Upload resumes** (CSV with `ID` and `Resume` columns) 📄
3. **Enter a job description** to find matching candidates 💼
4. **Get AI-powered insights** and candidate recommendations 🤖

#### ✨ Key Features

- **Smart Retrieval**: Uses RAG Fusion for better candidate matching
- **Real-time Analysis**: Get instant insights on candidate fit
- **Export Results**: Download candidate lists and reports
- **Analytics Dashboard**: View statistics and trends
- **Multi-Model Support**: Works with GPT-4, GPT-3.5, and more

#### 💡 Pro Tips

- Be specific in your job descriptions for better matches
- Use the analytics tab to understand your candidate pool
- Export results for further analysis in Excel/CSV
"""

info_message = """
### 📚 Documentation

#### 📤 Uploading Resumes

Your CSV file must contain two columns:
- **ID**: Unique identifier for each candidate
- **Resume**: Full text content of the resume

The system will automatically index your resumes for fast retrieval.

#### ⚙️ Configuration

- **RAG Mode**: Choose between Generic RAG or RAG Fusion
  - Generic RAG: Faster, good for simple queries
  - RAG Fusion: Better for complex, multi-faceted job descriptions
  
- **Model Selection**: Choose your preferred OpenAI model
  - Recommended: gpt-4o-mini (cost-effective)
  - Best quality: gpt-4 or gpt-4-turbo

#### 🔒 Privacy & Security

- All processing happens in real-time
- No data is permanently stored on this server
- Resume text you query is sent to OpenAI using your API key, under OpenAI's data policies
- You bring your own OpenAI API key; it is kept only in your browser session's memory
- The key is never stored on the server, logged, or shared
- Uploaded files are processed in memory only

#### 🎓 How It Works

1. **Query Processing**: Your job description is analyzed
2. **Semantic Search**: Resumes are matched using OpenAI embeddings (billed to your key, about $0.01 per 1,000 resumes)
3. **RAG Fusion** (if enabled): Multiple query perspectives improve results
4. **LLM Analysis**: AI provides detailed candidate insights
5. **Ranking**: Candidates are ranked by relevance
"""

about_message = """
### 🎯 About AI Resume Screener Pro

**Version 2.0** - Enhanced RAG Pipeline for Intelligent Resume Screening

This system leverages state-of-the-art language models and semantic search to revolutionize the resume screening process. Built with:

- **LangChain** for RAG pipeline orchestration
- **FAISS** for efficient vector similarity search
- **OpenAI GPT** for intelligent analysis
- **Streamlit** for intuitive user interface

#### 🚀 What Makes This Different

- **Advanced RAG Fusion**: Better candidate matching through multi-perspective queries
- **Real-time Analytics**: Instant insights into your candidate pool
- **Export Capabilities**: Download results for further analysis
- **Modern UI**: Clean, professional interface designed for productivity
- **Scalable Architecture**: Handles thousands of resumes efficiently

#### 📊 Performance

- **Speed**: Processes queries in seconds
- **Accuracy**: High precision candidate matching
"""

# ---------------------------------------------------------------------------
# Shared (process-wide) resources
# ---------------------------------------------------------------------------
def make_embeddings(api_key: str):
    """Per-user OpenAI embeddings client. Never cached across sessions, because it
    carries that user's key. No model is loaded on the server, so RAM stays small."""
    from langchain_openai import OpenAIEmbeddings
    return OpenAIEmbeddings(
        model=EMBEDDING_MODEL,
        dimensions=EMBEDDING_DIMENSIONS,
        api_key=api_key,
        chunk_size=EMBEDDING_BATCH,
        # Chunks are <=1,024 characters, far below the model's 8k-token limit, so the
        # tiktoken length check (and its tokenizer download) isn't needed.
        check_embedding_ctx_length=False,
        max_retries=2,
        timeout=60,
    )


@st.cache_resource(show_spinner=False)
def get_index_semaphore():
    """Global cap on simultaneous indexing jobs across all sessions."""
    import threading
    return threading.BoundedSemaphore(MAX_CONCURRENT_INDEX_JOBS)


def fail(user_message: str, exc: Exception = None):
    """Show a short message to the user; keep technical details in server logs."""
    if exc is not None:
        logger.error("%s: %s: %s", user_message, type(exc).__name__, exc)
    st.error(f"❌ {user_message}")


def clean_resume_df(df):
    """Validate and bound an uploaded resume table. Returns (df, notes)."""
    notes = []
    df = df[["ID", "Resume"]].dropna(subset=["Resume"]).copy()
    df["ID"] = df["ID"].astype(str).str.strip().str.slice(0, 100)
    df["Resume"] = df["Resume"].astype(str)
    df = df[df["Resume"].str.strip() != ""]
    if len(df) > MAX_RESUMES:
        notes.append(f"Only the first {MAX_RESUMES} resumes were indexed.")
        df = df.head(MAX_RESUMES)
    too_long = df["Resume"].str.len() > MAX_RESUME_CHARS
    if too_long.any():
        notes.append(f"{int(too_long.sum())} resume(s) were truncated to {MAX_RESUME_CHARS:,} characters.")
        df["Resume"] = df["Resume"].str.slice(0, MAX_RESUME_CHARS)
    return df.reset_index(drop=True), notes


# ---------------------------------------------------------------------------
# API key helpers (bring-your-own-key)
# ---------------------------------------------------------------------------
def key_fingerprint(api_key: str) -> str:
    """Non-reversible fingerprint so we can cache verification without keeping
    a second copy of the raw key around."""
    import hashlib
    return hashlib.sha256(api_key.encode()).hexdigest()


def verify_api_key(api_key: str):
    """Validate the key with a free ``models.list`` call (no tokens billed).

    Returns ``(ok, error_message, available_model_ids)``. Successful results are
    cached per session by key fingerprint so we don't re-check on every query.
    """
    if not api_key or not api_key.startswith("sk-"):
        return False, "That doesn't look like an OpenAI API key (it should start with `sk-`).", []

    fp = key_fingerprint(api_key)
    if st.session_state.get("verified_key_fp") == fp:
        return True, "", st.session_state.get("available_models", [])

    try:
        from openai import OpenAI, AuthenticationError, PermissionDeniedError, RateLimitError
    except ImportError:
        return False, "The `openai` package is not installed on the server.", []

    try:
        models = OpenAI(api_key=api_key, timeout=15).models.list()
        model_ids = [m.id for m in models.data]
    except AuthenticationError:
        return False, "OpenAI rejected this API key. Please check it and try again.", []
    except PermissionDeniedError:
        return False, "This API key doesn't have permission to access OpenAI models.", []
    except RateLimitError:
        return False, "Your OpenAI account is rate-limited or out of credits.", []
    except Exception as e:  # network errors etc. - don't echo the key
        return False, f"Couldn't reach OpenAI to verify the key ({type(e).__name__}).", []

    st.session_state.verified_key_fp = fp
    st.session_state.available_models = model_ids
    return True, "", model_ids


# Initialize session state - make everything lazy to avoid blocking startup
if "chat_history" not in st.session_state:
    st.session_state.chat_history = [AIMessage(content=welcome_message)]

# Don't load data on startup - only when needed
if "df" not in st.session_state:
    st.session_state.df = None
    st.session_state.data_loaded = False

# Lazy load embedding model - only when needed (not on startup)
if "embedding_model" not in st.session_state:
    st.session_state.embedding_model = None
if "upload_count" not in st.session_state:
    st.session_state.upload_count = 0
if "last_query_time" not in st.session_state:
    st.session_state.last_query_time = 0.0

# Don't load vectorstore on startup - completely lazy
if "rag_pipeline" not in st.session_state:
    st.session_state.rag_pipeline = None

if "resume_list" not in st.session_state:
    st.session_state.resume_list = []

if "last_uploaded_file_id" not in st.session_state:
    st.session_state.last_uploaded_file_id = None

if "query_stats" not in st.session_state:
    st.session_state.query_stats = {
        "total_queries": 0,
        "total_candidates_found": 0,
        "avg_response_time": 0,
        "queries_today": []
    }

# Header
st.markdown("""
<div class="header-container">
    <div class="header-title">🎯 AI Resume Screener Pro</div>
    <div class="header-subtitle">Intelligent Candidate Matching with RAG Technology</div>
</div>
""", unsafe_allow_html=True)

# Stats dashboard
col1, col2, col3, col4 = st.columns(4)
with col1:
    resume_count = len(st.session_state.df) if st.session_state.df is not None else 0
    st.metric("📊 Total Resumes", resume_count)
with col2:
    st.metric("🔍 Queries Today", len(st.session_state.query_stats["queries_today"]))
with col3:
    st.metric("⚡ Avg Response", f"{st.session_state.query_stats['avg_response_time']:.1f}s")
with col4:
    st.metric("✅ Candidates Found", st.session_state.query_stats["total_candidates_found"])

st.divider()

# Sidebar
with st.sidebar:
    st.markdown("### ⚙️ Control Panel")
    
    # Bring-your-own-key: every user enters their own OpenAI API key.
    st.markdown("#### 🔑 OpenAI API Key")
    st.text_input(
        "OpenAI API Key",
        type="password",
        key="user_api_key",
        placeholder="sk-...",
        label_visibility="collapsed",
        help="Your key is used only for your own requests and is kept in this "
             "browser session's memory. It is never stored on the server.",
    )
    st.session_state.api_key = st.session_state.get("user_api_key", "").strip()
    if not st.session_state.api_key:
        st.caption("Get a key at [platform.openai.com/api-keys](https://platform.openai.com/api-keys)")
    elif not st.session_state.api_key.startswith("sk-"):
        st.warning("OpenAI keys start with `sk-`", icon="⚠️")
    elif st.session_state.get("verified_key_fp") == key_fingerprint(st.session_state.api_key):
        st.success("API key verified", icon="✅")
    else:
        st.info("Key will be verified on your first query", icon="ℹ️")
    
    # Configuration
    st.markdown("#### 🎛️ Configuration")
    rag_mode = st.selectbox(
        "RAG Mode", 
        ["Generic RAG", "RAG Fusion"], 
        index=0,
        key="rag_selection",
        help="RAG Fusion provides better results for complex queries"
    )
    
    gpt_model = st.selectbox(
        "🤖 GPT Model",
        ALLOWED_MODELS,
        index=0,
        key="gpt_selection",
        help="Billed to your own OpenAI key. gpt-4o-mini is the cheapest good option."
    )
    
    # File upload
    st.markdown("#### 📤 Data Management")
    uploaded_file = st.file_uploader(
        "Upload Resumes (CSV)", 
        type=["csv"], 
        key="uploaded_file",
        help=f"CSV with 'ID' and 'Resume' columns. Max {MAX_UPLOAD_MB} MB, {MAX_RESUMES:,} resumes."
    )
    
    if uploaded_file is not None:
        # Check if this is a new file (avoid re-processing the same file)
        file_id = uploaded_file.file_id if hasattr(uploaded_file, 'file_id') else id(uploaded_file)
        if st.session_state.last_uploaded_file_id != file_id:
            # Mark as handled up front so a rejected file isn't re-processed on every rerun
            st.session_state.last_uploaded_file_id = file_id
            key_ok, key_error = False, ""
            if st.session_state.api_key:
                with st.spinner("🔑 Verifying your API key..."):
                    key_ok, key_error, _ = verify_api_key(st.session_state.api_key)
            if not key_ok:
                # Not marked as handled: the file is indexed automatically once a valid key is entered
                st.session_state.last_uploaded_file_id = None
                st.warning(f"🔑 {key_error or 'Enter your OpenAI API key above first.'} "
                           "Indexing uses your key for embeddings; the file will index automatically once the key works.")
            elif getattr(uploaded_file, "size", 0) > MAX_UPLOAD_MB * 1024 * 1024:
                fail(f"File is larger than {MAX_UPLOAD_MB} MB.")
            elif st.session_state.upload_count >= MAX_UPLOADS_PER_SESSION:
                fail(f"Upload limit reached ({MAX_UPLOADS_PER_SESSION} per session). Refresh the page to start over.")
            else:
                st.session_state.upload_count += 1
                try:
                    import pandas as pd
                    df_load = pd.read_csv(uploaded_file, nrows=MAX_RESUMES + 1, on_bad_lines="skip")
                except Exception as e:
                    df_load = None
                    fail("Couldn't read that file. Please upload a valid CSV.", e)

                if df_load is not None and not {"ID", "Resume"}.issubset(df_load.columns):
                    fail("CSV must contain 'ID' and 'Resume' columns.")
                elif df_load is not None:
                    df_load, notes = clean_resume_df(df_load)
                    sem = get_index_semaphore()
                    if len(df_load) == 0:
                        fail("No non-empty resumes found in the file.")
                    elif not sem.acquire(blocking=False):
                        # Let the user retry the same file once the server is free
                        st.session_state.last_uploaded_file_id = None
                        st.session_state.upload_count -= 1
                        st.warning("⏳ The server is busy indexing another upload. Please try again in a minute.")
                    else:
                        try:
                            from ingest_data import ingest
                            from retriever import SelfQueryRetriever

                            st.session_state.embedding_model = make_embeddings(st.session_state.api_key)
                            with st.spinner("🔄 Indexing resumes... This may take a moment."):
                                vectordb = ingest(df_load, "Resume", st.session_state.embedding_model)
                                st.session_state.rag_pipeline = SelfQueryRetriever(vectordb, df_load)
                                st.session_state.df = df_load
                                st.session_state.data_loaded = True
                            st.success(f"✅ Indexed {len(df_load)} resumes!")
                            for note in notes:
                                st.info(note)
                        except Exception as e:
                            fail("Indexing failed. Check that your OpenAI key has credits, then try again.", e)
                        finally:
                            sem.release()
    
    # Actions
    st.markdown("#### 🛠️ Actions")
    if st.button("🗑️ Clear Conversation", use_container_width=True):
        st.session_state.chat_history = [AIMessage(content=welcome_message)]
        st.session_state.resume_list = []
        st.rerun()
    
    # Export results
    if st.session_state.resume_list:
        st.markdown("#### 📥 Export Results")
        export_data = {
            "query": st.session_state.chat_history[-2].content if len(st.session_state.chat_history) > 1 else "",
            "candidates": st.session_state.resume_list,
            "timestamp": datetime.now().isoformat(),
            "rag_mode": rag_mode,
            "model": gpt_model
        }
        st.download_button(
            "💾 Download Results (JSON)",
            data=json.dumps(export_data, indent=2),
            file_name=f"resume_results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
            mime="application/json",
            use_container_width=True
        )
    
    st.divider()
    
    # Info tabs
    tab1, tab2, tab3 = st.tabs(["📖 Info", "📚 Docs", "ℹ️ About"])
    
    with tab1:
        st.markdown(info_message)
    
    with tab2:
        st.markdown("""
        ### 📚 User Guide
        
        **Getting Started:**
        1. Upload resumes or use default dataset
        2. Enter job description
        3. Review AI recommendations
        
        **Best Practices:**
        - Use detailed job descriptions
        - Include required skills and experience
        - Specify company culture fit if relevant
        - Review multiple candidates for comparison
        """)
    
    with tab3:
        st.markdown(about_message)
        st.markdown("---")
        st.markdown("**Built with ❤️ using RAG Technology**")

# Main chat interface
st.markdown("### 💬 Chat with AI Resume Screener")

# Display chat history
for message in st.session_state.chat_history:
    if isinstance(message, AIMessage):
        with st.chat_message("assistant"):
            st.markdown(message.content)
    elif isinstance(message, HumanMessage):
        with st.chat_message("user"):
            st.markdown(message.content)
    else:
        with st.chat_message("assistant"):
            message[0].render(*message[1:])

# Don't hard-stop the page without a key; uploads and queries each check for it.
if not st.session_state.api_key:
    st.warning("🔑 **Enter your OpenAI API key in the sidebar** to start screening candidates. "
               "Your key stays in your session and is never stored on our server.")

# Check if data is loaded - but don't block the UI, just show a message
if st.session_state.df is None or len(st.session_state.df) == 0:
    st.info("📤 **Welcome!** Please upload a CSV file with resumes (ID and Resume columns) to get started.")
    # Don't stop - allow user to see the UI and upload file

# Check if vectorstore is available - but don't block the UI
if st.session_state.rag_pipeline is None:
    # Only show warning if user tries to query, not on page load
    pass  # Will be checked when user submits a query

# Chat input
user_query = st.chat_input("💬 Enter a job description or ask about candidates...", max_chars=MAX_QUERY_CHARS)

if user_query and user_query.strip():
    # Per-session rate limits (protect server CPU and the user's own OpenAI spend)
    if len(user_query) > MAX_QUERY_CHARS:
        fail(f"Query is too long (max {MAX_QUERY_CHARS:,} characters).")
        st.stop()
    if st.session_state.query_stats["total_queries"] >= MAX_QUERIES_PER_SESSION:
        fail(f"Query limit reached ({MAX_QUERIES_PER_SESSION} per session). Refresh the page to start a new session.")
        st.stop()
    wait = QUERY_COOLDOWN_SECONDS - (time.time() - st.session_state.last_query_time)
    if wait > 0:
        st.warning(f"⏳ Please wait {wait:.0f}s before the next query.")
        st.stop()
    st.session_state.last_query_time = time.time()

    if not st.session_state.api_key:
        st.error("🔑 Please enter your OpenAI API key in the sidebar first.")
        st.stop()

    # Check if data is loaded before processing query
    if st.session_state.df is None or len(st.session_state.df) == 0:
        st.error("❌ No resume data loaded. Please upload a CSV file first.")
        st.stop()
    
    if st.session_state.rag_pipeline is None:
        st.error("⚠️ **No resume data indexed yet.** Please upload a CSV file to index your resumes.")
        st.stop()
    
    # Lazy import heavy packages only when needed
    from llm_agent import ChatBot
    import chatbot_verbosity as chatbot_verbosity
    
    # Validate the user's key (cached after first success)
    with st.spinner("🔑 Verifying your API key..."):
        key_ok, key_error, available_models = verify_api_key(st.session_state.api_key)
    if not key_ok:
        st.error(f"❌ {key_error}")
        st.stop()

    if available_models and st.session_state.gpt_selection not in available_models:
        st.error(f"❌ Model `{st.session_state.gpt_selection}` isn't available for your API key. "
                 "Try `gpt-4o-mini`.")
        st.stop()
    
    # Initialize retriever and LLM only when needed
    retriever = st.session_state.rag_pipeline
    llm = ChatBot(
        api_key=st.session_state.api_key,
        model=st.session_state.gpt_selection,
    )
    
    # Add user message
    with st.chat_message("user"):
        st.markdown(user_query)
    st.session_state.chat_history.append(HumanMessage(content=user_query))
    
    # Generate response
    with st.chat_message("assistant"):
        start_time = time.time()
        try:
            with st.spinner("🤖 Analyzing candidates (this may take 10-30 seconds)..."):
                try:
                    document_list = retriever.retrieve_docs(
                        user_query, 
                        llm, 
                        st.session_state.rag_selection
                    )
                    query_type = retriever.meta_data["query_type"]
                    st.session_state.resume_list = document_list
                except Exception as e:
                    fail("Couldn't retrieve candidates. Check your API key/credits and try again.", e)
                    st.stop()
            
            with st.spinner("🤖 Generating response..."):
                stream_message = llm.generate_message_stream(
                    user_query, 
                    document_list, 
                    [], 
                    query_type
                )
        except Exception as e:
            fail("Something went wrong while generating the answer. Please try again.", e)
            st.stop()
        
        end_time = time.time()
        response_time = end_time - start_time
        
        # Display response
        try:
            response = st.write_stream(stream_message)
        except Exception as e:
            fail("The AI response was interrupted. Please try again.", e)
            st.stop()
        
        # Display retriever details
        chatbot_verbosity.render(
            document_list, 
            retriever.meta_data, 
            response_time
        )
        
        # Update stats
        st.session_state.query_stats["total_queries"] += 1
        st.session_state.query_stats["total_candidates_found"] += len(document_list)
        st.session_state.query_stats["queries_today"].append({
            "time": datetime.now().isoformat(),
            "query": user_query,
            "candidates": len(document_list)
        })
        
        # Update average response time
        total_time = st.session_state.query_stats["avg_response_time"] * (st.session_state.query_stats["total_queries"] - 1)
        st.session_state.query_stats["avg_response_time"] = (total_time + response_time) / st.session_state.query_stats["total_queries"]
        
        # Add to chat history
        st.session_state.chat_history.append(AIMessage(content=response))
        # Store metadata for verbosity display
        st.session_state.last_meta_data = {
            "document_list": document_list,
            "meta_data": retriever.meta_data,
            "response_time": response_time
        }

# Analytics section (if there are results)
if st.session_state.resume_list and len(st.session_state.chat_history) > 0:
    # Get last response time from stored metadata
    last_response_time = 0
    if hasattr(st.session_state, 'last_meta_data'):
        last_response_time = st.session_state.last_meta_data.get("response_time", 0)
    
    st.divider()
    st.markdown("### 📊 Candidate Analysis")
    
    col1, col2 = st.columns(2)
    with col1:
        st.metric("🎯 Candidates Found", len(st.session_state.resume_list))
    with col2:
        if last_response_time > 0:
            st.metric("⏱️ Response Time", f"{last_response_time:.2f}s")
    
    # Display candidate previews
    with st.expander("👥 View Candidate Details", expanded=False):
        for i, candidate in enumerate(st.session_state.resume_list[:5], 1):
            st.markdown(f"**Candidate {i}**")
            st.text_area("", candidate, height=150, key=f"candidate_{i}", disabled=True)
            st.divider()

