-- Server-side ingestion: one round trip per page of releases instead of ~20 per release.
-- Python normalises each OCDS release (pa/ocds.py) and sends a JSON array; this function
-- applies exactly the same storage rules as the original Python code did.
--
-- Element shape:
-- { source, release_id, ocid, hash, source_url, human_url, published_at, raw, raw_sanitised, run_id,
--   force_doc_id (optional: re-normalise an existing document),
--   notice: {stage, tags[], notice_type, title, description, value_amount, value_currency, value_kind,
--            cpv_codes[], procurement_method, tender_deadline, contract_start, contract_end, is_framework},
--   buyer_key,
--   parties: [{key, name, norm, country, postcode, ch, is_buyer, is_supplier, identifiers: [[scheme,id],...]}],
--   awards: [{award_id, status, award_date, value_amount, value_currency, contract_start, contract_end,
--             date_signed, value_source, supplier_keys: [...]}] }

create or replace function pa_resolve_org(p jsonb, doc_id bigint) returns bigint
language plpgsql as $$
declare
    v_org bigint;
    ch text := nullif(p->>'ch', '');
    ident jsonb;
begin
    if ch is not null then
        select id into v_org from organisations where companies_house_number = ch;
    end if;
    if v_org is null then
        select id into v_org from organisations
         where normalised_name = p->>'norm'
           and coalesce(upper(replace(postcode,' ','')),'') = coalesce(upper(replace(p->>'postcode',' ','')),'')
           and (companies_house_number is null or companies_house_number = ch)
         order by id limit 1;
    end if;
    if v_org is null then
        insert into organisations (name, normalised_name, country, postcode, companies_house_number, is_buyer, is_supplier)
        values (p->>'name', p->>'norm', p->>'country', p->>'postcode', ch,
                (p->>'is_buyer')::boolean, (p->>'is_supplier')::boolean)
        returning id into v_org;
    else
        update organisations set is_buyer = is_buyer or (p->>'is_buyer')::boolean,
                                 is_supplier = is_supplier or (p->>'is_supplier')::boolean,
                                 companies_house_number = coalesce(companies_house_number, ch)
         where id = v_org;
    end if;
    insert into organisation_names values (v_org, p->>'name') on conflict do nothing;
    for ident in select * from jsonb_array_elements(coalesce(p->'identifiers', '[]'::jsonb)) loop
        insert into organisation_identifiers values (v_org, ident->>0, ident->>1, doc_id) on conflict do nothing;
    end loop;
    return v_org;
end $$;

create or replace function pa_ingest_page(page jsonb) returns int
language plpgsql as $$
declare
    r jsonb; n jsonb; p jsonb; a jsonb; sk text;
    doc_id bigint; ver int; v_notice bigint; award_pk bigint; v_buyer bigint; v_org bigint;
    orgs jsonb;
    new_count int := 0;
begin
    for r in select * from jsonb_array_elements(page) loop
        n := r->'notice';
        if r ? 'force_doc_id' then
            doc_id := (r->>'force_doc_id')::bigint;
        else
            select id into doc_id from source_documents
             where source = r->>'source' and external_id = r->>'release_id' and content_sha256 = r->>'hash';
            if found then
                continue;                                  -- identical document already stored
            end if;
            select coalesce(max(version),0)+1 into ver from source_documents
             where source = r->>'source' and external_id = r->>'release_id';
            insert into source_documents (source, external_id, ocid, content_sha256, version, source_url, human_url,
                                          published_at, ingestion_run_id, raw, raw_sanitised)
            values (r->>'source', r->>'release_id', r->>'ocid', r->>'hash', ver, r->>'source_url', r->>'human_url',
                    (r->>'published_at')::timestamptz, nullif(r->>'run_id','')::bigint, r->'raw',
                    coalesce((r->>'raw_sanitised')::boolean, false))
            returning id into doc_id;
            new_count := new_count + 1;
        end if;

        orgs := '{}'::jsonb;
        for p in select * from jsonb_array_elements(coalesce(r->'parties','[]'::jsonb)) loop
            if (p->>'is_buyer')::boolean or (p->>'is_supplier')::boolean then
                v_org := pa_resolve_org(p, doc_id);
                orgs := orgs || jsonb_build_object(p->>'key', v_org);
            end if;
        end loop;
        v_buyer := nullif(orgs->>(r->>'buyer_key'), '')::bigint;

        select id into v_notice from notices where source = r->>'source' and release_id = r->>'release_id';
        if found then
            update notices set ocid = r->>'ocid', source_document_id = doc_id, stage = n->>'stage',
                   tags = array(select jsonb_array_elements_text(n->'tags')), notice_type = n->>'notice_type',
                   title = n->>'title', description = n->>'description', buyer_id = v_buyer,
                   value_amount = (n->>'value_amount')::numeric, value_currency = n->>'value_currency',
                   value_kind = n->>'value_kind', cpv_codes = array(select jsonb_array_elements_text(n->'cpv_codes')),
                   procurement_method = n->>'procurement_method', tender_deadline = (n->>'tender_deadline')::timestamptz,
                   contract_start = (n->>'contract_start')::date, contract_end = (n->>'contract_end')::date,
                   published_at = (r->>'published_at')::timestamptz, human_url = r->>'human_url',
                   is_framework = (n->>'is_framework')::boolean,
                   procurement_kind = coalesce(n->>'procurement_kind', 'contract'),
                   parent_framework_ocid = n->>'parent_framework_ocid'
             where id = v_notice;
            delete from awards where awards.notice_id = v_notice;
        else
            insert into notices (source, release_id, ocid, source_document_id, stage, tags, notice_type, title,
                                 description, buyer_id, value_amount, value_currency, value_kind, cpv_codes,
                                 procurement_method, tender_deadline, contract_start, contract_end, published_at,
                                 human_url, is_framework, procurement_kind, parent_framework_ocid)
            values (r->>'source', r->>'release_id', r->>'ocid', doc_id, n->>'stage',
                    array(select jsonb_array_elements_text(n->'tags')), n->>'notice_type', n->>'title',
                    n->>'description', v_buyer, (n->>'value_amount')::numeric, n->>'value_currency', n->>'value_kind',
                    array(select jsonb_array_elements_text(n->'cpv_codes')), n->>'procurement_method',
                    (n->>'tender_deadline')::timestamptz, (n->>'contract_start')::date, (n->>'contract_end')::date,
                    (r->>'published_at')::timestamptz, r->>'human_url', (n->>'is_framework')::boolean,
                    coalesce(n->>'procurement_kind', 'contract'), n->>'parent_framework_ocid')
            returning id into v_notice;
        end if;

        -- framework status belongs to the whole procurement
        if (n->>'is_framework')::boolean then
            update notices set is_framework = true, procurement_kind = 'framework'
             where ocid = r->>'ocid' and not is_framework and procurement_kind <> 'call_off';
        elsif coalesce(n->>'procurement_kind', 'contract') <> 'call_off'
              and exists (select 1 from notices where ocid = r->>'ocid' and is_framework) then
            update notices set is_framework = true, procurement_kind = 'framework' where id = v_notice;
        end if;

        for a in select * from jsonb_array_elements(coalesce(r->'awards','[]'::jsonb)) loop
            insert into awards (notice_id, ocid, award_id, status, award_date, value_amount, value_currency,
                                contract_start, contract_end, date_signed, value_source,
                                max_extent_date, has_renewal, has_options, value_includes_vat, date_published)
            values (v_notice, r->>'ocid', a->>'award_id', a->>'status', (a->>'award_date')::date,
                    (a->>'value_amount')::numeric, a->>'value_currency', (a->>'contract_start')::date,
                    (a->>'contract_end')::date, (a->>'date_signed')::date, a->>'value_source',
                    (a->>'max_extent_date')::date, (a->>'has_renewal')::boolean, (a->>'has_options')::boolean,
                    coalesce((a->>'value_includes_vat')::boolean, false), (a->>'date_published')::timestamptz)
            on conflict (notice_id, award_id) do update set status = excluded.status
            returning id into award_pk;
            for sk in select * from jsonb_array_elements_text(coalesce(a->'supplier_keys','[]'::jsonb)) loop
                if orgs ? sk then
                    insert into award_suppliers values (award_pk, (orgs->>sk)::bigint) on conflict do nothing;
                end if;
            end loop;
        end loop;

        insert into procurement_processes (ocid, source, title, buyer_id, latest_stage, first_published_at, last_published_at)
        values (r->>'ocid', r->>'source', n->>'title', v_buyer, n->>'stage',
                (r->>'published_at')::timestamptz, (r->>'published_at')::timestamptz)
        on conflict (ocid) do update set
            title = coalesce(excluded.title, procurement_processes.title),
            buyer_id = coalesce(excluded.buyer_id, procurement_processes.buyer_id),
            latest_stage = case when excluded.last_published_at >= coalesce(procurement_processes.last_published_at, excluded.last_published_at)
                                then excluded.latest_stage else procurement_processes.latest_stage end,
            first_published_at = least(procurement_processes.first_published_at, excluded.first_published_at),
            last_published_at = greatest(procurement_processes.last_published_at, excluded.last_published_at);
    end loop;
    return new_count;
end $$;
