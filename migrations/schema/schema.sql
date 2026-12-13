\restrict sckneOyV6y1uu4UQnRPTbV1weYolWSPOlDRJ3GhxNq9UfPAkntCmrvPWvqtH8BV

-- Dumped from database version 18.4 (Debian 18.4-1.pgdg13+1)
-- Dumped by pg_dump version 18.6

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: offers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.offers (
    id bigint NOT NULL,
    source_id bigint NOT NULL,
    raw_page_id bigint,
    operation_id integer,
    raw_operation text NOT NULL,
    raw_price text,
    price_type text NOT NULL,
    price_min numeric(12,2),
    price_max numeric(12,2),
    currency text DEFAULT 'RUB'::text NOT NULL,
    unit text DEFAULT 'unknown'::text NOT NULL,
    work_scope text DEFAULT 'unknown'::text NOT NULL,
    conditions jsonb DEFAULT '{"parts": "unknown", "callout": "unknown", "min_order": "unknown", "surcharges": "unknown", "diagnostics": "unknown", "disassembly": "unknown", "zero_condition": "unknown"}'::jsonb NOT NULL,
    condition_text text,
    rule_version text DEFAULT 'v1'::text NOT NULL,
    llm_model text,
    parsed_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_offers_price_bounds CHECK (((price_max IS NULL) OR ((price_min IS NOT NULL) AND (price_max >= price_min)))),
    CONSTRAINT offers_price_max_check CHECK (((price_max IS NULL) OR (price_max >= (0)::numeric))),
    CONSTRAINT offers_price_min_check CHECK (((price_min IS NULL) OR (price_min >= (0)::numeric))),
    CONSTRAINT offers_price_type_check CHECK ((price_type = ANY (ARRAY['exact'::text, 'from'::text, 'range'::text, 'zero_conditional'::text, 'negotiable'::text, 'missing'::text]))),
    CONSTRAINT offers_unit_check CHECK ((unit = ANY (ARRAY['per_service'::text, 'per_hour'::text, 'per_item'::text, 'unknown'::text]))),
    CONSTRAINT offers_work_scope_check CHECK ((work_scope = ANY (ARRAY['work_only'::text, 'with_parts'::text, 'diagnostics_only'::text, 'callout_only'::text, 'unknown'::text])))
);


--
-- Name: offers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.offers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: offers_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.offers_id_seq OWNED BY public.offers.id;


--
-- Name: operations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations (
    id integer NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    category text DEFAULT 'ремонт ноутбуков'::text NOT NULL
);


--
-- Name: operations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.operations_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: operations_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.operations_id_seq OWNED BY public.operations.id;


--
-- Name: raw_pages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.raw_pages (
    id bigint NOT NULL,
    source_id bigint NOT NULL,
    url text NOT NULL,
    http_status integer,
    is_available boolean DEFAULT true NOT NULL,
    content_hash text,
    raw_html text,
    raw_text text,
    fetched_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: raw_pages_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.raw_pages_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: raw_pages_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.raw_pages_id_seq OWNED BY public.raw_pages.id;


--
-- Name: schema_migrations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.schema_migrations (
    version character varying NOT NULL
);


--
-- Name: scrape_errors; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.scrape_errors (
    id bigint NOT NULL,
    source_id bigint,
    url text NOT NULL,
    stage text NOT NULL,
    http_status integer,
    error_message text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT scrape_errors_stage_check CHECK ((stage = ANY (ARRAY['fetch'::text, 'extract'::text, 'llm_parse'::text, 'save'::text])))
);


--
-- Name: scrape_errors_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.scrape_errors_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: scrape_errors_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.scrape_errors_id_seq OWNED BY public.scrape_errors.id;


--
-- Name: sources; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sources (
    id bigint NOT NULL,
    company_name text NOT NULL,
    company_group text,
    city text NOT NULL,
    url text NOT NULL,
    source_kind text DEFAULT 'company_site'::text NOT NULL,
    discovery_type text NOT NULL,
    source_platform text NOT NULL,
    search_query text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT sources_discovery_type_check CHECK ((discovery_type = ANY (ARRAY['catalog'::text, 'search'::text, 'direct'::text]))),
    CONSTRAINT sources_source_kind_check CHECK ((source_kind = ANY (ARRAY['company_site'::text, 'catalog_card'::text])))
);


--
-- Name: sources_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.sources_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: sources_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.sources_id_seq OWNED BY public.sources.id;


--
-- Name: offers id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.offers ALTER COLUMN id SET DEFAULT nextval('public.offers_id_seq'::regclass);


--
-- Name: operations id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations ALTER COLUMN id SET DEFAULT nextval('public.operations_id_seq'::regclass);


--
-- Name: raw_pages id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.raw_pages ALTER COLUMN id SET DEFAULT nextval('public.raw_pages_id_seq'::regclass);


--
-- Name: scrape_errors id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scrape_errors ALTER COLUMN id SET DEFAULT nextval('public.scrape_errors_id_seq'::regclass);


--
-- Name: sources id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sources ALTER COLUMN id SET DEFAULT nextval('public.sources_id_seq'::regclass);


--
-- Name: offers offers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.offers
    ADD CONSTRAINT offers_pkey PRIMARY KEY (id);


--
-- Name: operations operations_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations
    ADD CONSTRAINT operations_code_key UNIQUE (code);


--
-- Name: operations operations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations
    ADD CONSTRAINT operations_pkey PRIMARY KEY (id);


--
-- Name: raw_pages raw_pages_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.raw_pages
    ADD CONSTRAINT raw_pages_pkey PRIMARY KEY (id);


--
-- Name: schema_migrations schema_migrations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.schema_migrations
    ADD CONSTRAINT schema_migrations_pkey PRIMARY KEY (version);


--
-- Name: scrape_errors scrape_errors_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scrape_errors
    ADD CONSTRAINT scrape_errors_pkey PRIMARY KEY (id);


--
-- Name: sources sources_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT sources_pkey PRIMARY KEY (id);


--
-- Name: sources sources_url_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT sources_url_key UNIQUE (url);


--
-- Name: idx_offers_operation_price_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_offers_operation_price_type ON public.offers USING btree (operation_id, price_type);


--
-- Name: idx_offers_rule_version; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_offers_rule_version ON public.offers USING btree (rule_version);


--
-- Name: idx_offers_source_parsed; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_offers_source_parsed ON public.offers USING btree (source_id, parsed_at DESC);


--
-- Name: idx_raw_pages_source_fetched; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_raw_pages_source_fetched ON public.raw_pages USING btree (source_id, fetched_at DESC);


--
-- Name: idx_scrape_errors_stage; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_scrape_errors_stage ON public.scrape_errors USING btree (stage, created_at DESC);


--
-- Name: idx_sources_city; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_sources_city ON public.sources USING btree (city);


--
-- Name: idx_sources_company_group; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_sources_company_group ON public.sources USING btree (company_group);


--
-- Name: offers offers_operation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.offers
    ADD CONSTRAINT offers_operation_id_fkey FOREIGN KEY (operation_id) REFERENCES public.operations(id) ON DELETE SET NULL;


--
-- Name: offers offers_raw_page_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.offers
    ADD CONSTRAINT offers_raw_page_id_fkey FOREIGN KEY (raw_page_id) REFERENCES public.raw_pages(id) ON DELETE SET NULL;


--
-- Name: offers offers_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.offers
    ADD CONSTRAINT offers_source_id_fkey FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: raw_pages raw_pages_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.raw_pages
    ADD CONSTRAINT raw_pages_source_id_fkey FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: scrape_errors scrape_errors_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scrape_errors
    ADD CONSTRAINT scrape_errors_source_id_fkey FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE SET NULL;


--
-- PostgreSQL database dump complete
--

\unrestrict sckneOyV6y1uu4UQnRPTbV1weYolWSPOlDRJ3GhxNq9UfPAkntCmrvPWvqtH8BV


--
-- Dbmate schema migrations
--

INSERT INTO public.schema_migrations (version) VALUES
    ('20261207101850'),
    ('20261207101919');
