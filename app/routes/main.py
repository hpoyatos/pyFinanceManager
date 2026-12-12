from flask import Blueprint, render_template, request
from app import db
from app.models import Transacao, Orcamento, Categoria, Conta, Estabelecimento
from sqlalchemy import func
from datetime import datetime
from dateutil.relativedelta import relativedelta

bp = Blueprint('main', __name__)

@bp.route('/')
@bp.route('/dashboard/<periodo>')
def index(periodo=None):
    if not periodo:
        now = datetime.now()
        periodo = f"{now.year}-{now.month:02d}"
    
    try:
        ano_atual, mes_atual = map(int, periodo.split('-'))
        data_atual = datetime(ano_atual, mes_atual, 1)
    except ValueError:
        now = datetime.now()
        ano_atual, mes_atual = now.year, now.month
        data_atual = datetime(ano_atual, mes_atual, 1)

    prev_date = data_atual - relativedelta(months=1)
    next_date = data_atual + relativedelta(months=1)
    prev_periodo = f"{prev_date.year}-{prev_date.month:02d}"
    next_periodo = f"{next_date.year}-{next_date.month:02d}"
    
    # Label Formatada
    meses_pt = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]
    periodo_extenso = f"{meses_pt[mes_atual-1]} / {ano_atual}"

    # Receitas Mes Atual
    receitas_mes = Transacao.query.filter(
        Transacao.tipo == 'receita',
        db.extract('month', Transacao.data) == mes_atual,
        db.extract('year', Transacao.data) == ano_atual
    ).with_entities(func.sum(Transacao.valor)).scalar() or 0.0

    # Despesas Mes Atual
    despesas_mes = Transacao.query.filter(
        Transacao.tipo == 'despesa',
        db.extract('month', Transacao.data) == mes_atual,
        db.extract('year', Transacao.data) == ano_atual
    ).with_entities(func.sum(Transacao.valor)).scalar() or 0.0
    
    # Saldo Previsto Geral (Saldo Inicial + Receitas - Despesas)
    contas = Conta.query.all()
    saldo_inicial_total = sum([c.saldo_inicial for c in contas])
    
    receitas_total = Transacao.query.filter_by(tipo='receita').with_entities(func.sum(Transacao.valor)).scalar() or 0.0
    despesas_total = Transacao.query.filter_by(tipo='despesa').with_entities(func.sum(Transacao.valor)).scalar() or 0.0
    saldo_previsto = saldo_inicial_total + receitas_total - despesas_total
    
    # Despesas por Categoria (Pie Chart) - Mes atual
    from sqlalchemy.orm import joinedload
    transacoes_mes = Transacao.query.options(
        joinedload(Transacao.categoria),
        joinedload(Transacao.estabelecimento).joinedload(Estabelecimento.categoria)
    ).filter(
        Transacao.tipo == 'despesa',
        db.extract('month', Transacao.data) == mes_atual,
        db.extract('year', Transacao.data) == ano_atual
    ).all()
    
    from collections import defaultdict
    cat_agrupada = defaultdict(float)
    cat_cor = {}
    cat_mapping = {}
    
    for t in transacoes_mes:
        # Tenta categoria direta, senão tenta herdar do estabelecimento
        cat = t.categoria
        if not cat and t.estabelecimento and t.estabelecimento.categoria:
            cat = t.estabelecimento.categoria

        if cat:
            # Agrupar pela categoria pai para o gráfico não ficar fragmentado
            cat_principal = cat.parent if cat.parent else cat
            cat_agrupada[cat_principal.nome] += float(t.valor)
            cat_cor[cat_principal.nome] = cat_principal.cor
            cat_mapping[cat_principal.nome] = cat_principal.id
        else:
            cat_agrupada['Outros'] += float(t.valor)
            cat_cor['Outros'] = '#95a5a6' # Cinza
            cat_mapping['Outros'] = 0
            
    cat_labels = list(cat_agrupada.keys())
    cat_values = [cat_agrupada[nome] for nome in cat_labels]
    cat_colors = [cat_cor[nome] for nome in cat_labels]
    cat_ids = [cat_mapping[nome] for nome in cat_labels]
    
    # Orçamento vs Realizado Mês Atual
    total_orcado = Orcamento.query.filter_by(ano=ano_atual, mes=mes_atual).with_entities(func.sum(Orcamento.valor_previsto)).scalar() or 0.0

    return render_template('dashboard.html', 
                           receitas_mes=receitas_mes, 
                           despesas_mes=despesas_mes, 
                           saldo_previsto=saldo_previsto,
                           cat_labels=cat_labels,
                           cat_values=cat_values,
                           cat_colors=cat_colors,
                           total_orcado=total_orcado,
                           total_realizado=despesas_mes,
                           periodo_extenso=periodo_extenso,
                           prev_periodo=prev_periodo,
                           next_periodo=next_periodo,
                           periodo=periodo,
                           cat_ids=cat_ids)

@bp.route('/dashboard/anual')
def annual_categories():
    ano_atual = datetime.now().year
    ano = request.args.get('ano', type=int) or ano_atual

    anos_db = db.session.query(func.extract('year', Transacao.data)).distinct().all()
    anos_disponiveis = sorted({int(a[0]) for a in anos_db if a[0] is not None} | {ano_atual})

    transacoes = Transacao.query.filter(
        func.extract('year', Transacao.data) == ano,
        Transacao.tipo.in_(['despesa', 'receita'])
    ).all()

    series_map = {}

    def add_to_series(key, nome, tipo, cor, month_idx, val, orcado=False, categoria_id=None, intervalos=None):
        if key not in series_map:
            series_map[key] = {
                'nome': nome,
                'tipo': tipo,
                'cor': cor,
                'valores': [0.0] * 12,
                'orcado': orcado,
                'categoria_id': categoria_id,
                'intervalos': intervalos or []
            }
        series_map[key]['valores'][month_idx] += val

    for t in transacoes:
        month_idx = t.data.month - 1
        if t.splits:
            for sp in t.splits:
                curr = sp.categoria
                visited = set()
                while curr and curr.id not in visited:
                    visited.add(curr.id)
                    add_to_series(f"cat_{curr.id}", curr.nome, curr.tipo, curr.cor or '#95a5a6', month_idx, float(sp.valor))
                    curr = curr.parent
            continue

        cat = t.categoria or (t.estabelecimento.categoria if t.estabelecimento else None)
        val = float(t.valor)
        if cat:
            curr = cat
            visited = set()
            while curr and curr.id not in visited:
                visited.add(curr.id)
                add_to_series(
                    f"cat_{curr.id}",
                    curr.nome,
                    curr.tipo,
                    curr.cor or '#95a5a6',
                    month_idx,
                    val,
                    categoria_id=curr.id
                )
                curr = curr.parent
        else:
            key = f"sem_cat_{t.tipo}"
            nome = f"Sem Categoria ({'Despesa' if t.tipo == 'despesa' else 'Receita'})"
            cor = '#e74c3c' if t.tipo == 'despesa' else '#2ecc71'
            add_to_series(key, nome, t.tipo, cor, month_idx, val)

    orcamentos = Orcamento.query.filter_by(ano=ano).all()
    categorias_orcadas = {cat.id: cat for cat in Categoria.query.filter(
        Categoria.id.in_([o.categoria_id for o in orcamentos if o.categoria_id])
    ).all()}

    todos_orcamentos = Orcamento.query.filter(
        Orcamento.categoria_id.isnot(None)
    ).order_by(Orcamento.ano, Orcamento.mes).all()
    periodos_por_categoria = {}
    for orcamento in todos_orcamentos:
        periodos_por_categoria.setdefault(orcamento.categoria_id, []).append(
            (orcamento.ano, orcamento.mes)
        )

    intervalos_por_categoria = {}
    for categoria_id, periodos in periodos_por_categoria.items():
        periodos = sorted(set(periodos))
        grupos = []
        inicio = fim = None
        for ano_periodo, mes_periodo in periodos:
            atual = ano_periodo * 12 + mes_periodo - 1
            if inicio is None:
                inicio = fim = atual
            elif atual == fim + 1:
                fim = atual
            else:
                grupos.append((inicio, fim))
                inicio = fim = atual
        if inicio is not None:
            grupos.append((inicio, fim))

        def formatar_ordinal(ordinal):
            ano_formatado, mes_base = divmod(ordinal, 12)
            return f"{mes_base + 1:02d}/{ano_formatado}"

        intervalos_por_categoria[categoria_id] = [
            f"{formatar_ordinal(inicio)} - {formatar_ordinal(fim)}"
            for inicio, fim in grupos
        ]

    for orcamento in orcamentos:
        categoria = categorias_orcadas.get(orcamento.categoria_id)
        if categoria:
            add_to_series(
                f"cat_orcada_{categoria.id}",
                f"{categoria.nome} (Orçado)",
                'despesa',
                categoria.cor or '#95a5a6',
                orcamento.mes - 1,
                float(orcamento.valor_previsto),
                orcado=True,
                categoria_id=categoria.id,
                intervalos=intervalos_por_categoria.get(categoria.id, [])
            )

    series = sorted(series_map.values(), key=lambda s: (s['tipo'], s['nome']))
    meses = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']

    return render_template(
        'annual_categories.html',
        ano=ano,
        anos_disponiveis=anos_disponiveis,
        meses=meses,
        series=series
    )
