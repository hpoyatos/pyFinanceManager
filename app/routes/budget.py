from flask import Blueprint, render_template, request, flash, redirect, url_for
from app import db
from app.models import Orcamento, Categoria, Transacao
from sqlalchemy import func
from datetime import datetime
from dateutil.relativedelta import relativedelta

bp = Blueprint('budget', __name__)

@bp.route('/')
def index():
    now = datetime.now()
    ano_atual = request.args.get('ano', type=int) or now.year
    mes_atual = request.args.get('mes', type=int) or now.month
    if mes_atual < 1 or mes_atual > 12:
        mes_atual = now.month

    orcamentos = Orcamento.query.filter_by(ano=ano_atual, mes=mes_atual)\
        .join(Categoria, Orcamento.categoria_id == Categoria.id)\
        .order_by(Categoria.nome)\
        .all()
    categorias = Categoria.query.all()

    realizados = {}
    transacoes = Transacao.query.filter(
        Transacao.tipo == 'despesa',
        func.extract('year', Transacao.data) == ano_atual,
        func.extract('month', Transacao.data) == mes_atual
    ).all()

    for transacao in transacoes:
        categoria = transacao.categoria
        if not categoria and transacao.estabelecimento:
            categoria = transacao.estabelecimento.categoria
        if categoria:
            atuais = set()
            while categoria and categoria.id not in atuais:
                realizados[categoria.id] = realizados.get(categoria.id, 0.0) + float(transacao.valor)
                atuais.add(categoria.id)
                categoria = categoria.parent

    itens = []
    for orcamento in orcamentos:
        realizado = realizados.get(orcamento.categoria_id, 0.0)
        itens.append({
            'orcamento': orcamento,
            'realizado': realizado,
            'saldo': float(orcamento.valor_previsto) - realizado
        })
    
    return render_template('budget/index.html', 
                           orcamentos=itens,
                           categorias=categorias, 
                           ano=ano_atual, 
                           mes=mes_atual)

@bp.route('/add', methods=['POST'])
def add():
    ano_inicial = request.form.get('ano_inicial', type=int)
    mes_inicial = request.form.get('mes_inicial', type=int)
    ano_final = request.form.get('ano_final', type=int) or ano_inicial
    mes_final = request.form.get('mes_final', type=int)
    categoria_id = request.form.get('categoria_id') or None
    valor_previsto = request.form.get('valor_previsto', type=float)
    
    if ano_inicial and mes_inicial and ano_final and mes_final and valor_previsto is not None and categoria_id:
        try:
            inicio = datetime(ano_inicial, mes_inicial, 1)
            fim = datetime(ano_final, mes_final, 1)
        except ValueError:
            flash('Informe meses válidos entre 1 e 12.', 'danger')
            return redirect(url_for('budget.index'))

        if inicio > fim:
            flash('O mês inicial não pode ser posterior ao mês final.', 'danger')
            return redirect(url_for(
                'budget.index',
                ano=ano_inicial,
                mes=mes_inicial
            ))

        quantidade = 0
        atual = inicio
        while atual <= fim:
            existe = Orcamento.query.filter_by(
                ano=atual.year,
                mes=atual.month,
                categoria_id=categoria_id
            ).first()
            if existe:
                existe.valor_previsto = valor_previsto
            else:
                db.session.add(Orcamento(
                    ano=atual.year,
                    mes=atual.month,
                    categoria_id=categoria_id,
                    valor_previsto=valor_previsto
                ))
            quantidade += 1
            atual += relativedelta(months=1)

        db.session.commit()
        flash(f'Orçamento registrado em {quantidade} mês(es).', 'success')
    else:
        flash('Preencha os campos obrigatórios!', 'danger')
        
    return redirect(url_for(
        'budget.index',
        ano=ano_final,
        mes=mes_final
    ))

@bp.route('/<int:id>/edit', methods=['POST'])
def edit(id):
    orcamento = db.session.get(Orcamento, id)
    if not orcamento:
        flash('Orçamento não encontrado.', 'danger')
        return redirect(url_for('budget.index'))

    valor_previsto = request.form.get('valor_previsto', type=float)
    if valor_previsto is None:
        flash('Informe um valor válido.', 'danger')
    else:
        orcamento.valor_previsto = valor_previsto
        db.session.commit()
        flash('Orçamento atualizado.', 'success')

    return redirect(url_for(
        'budget.index',
        ano=orcamento.ano,
        mes=orcamento.mes
    ))

@bp.route('/<int:id>/delete', methods=['POST'])
def delete(id):
    orcamento = db.session.get(Orcamento, id)
    if not orcamento:
        flash('Orçamento não encontrado.', 'danger')
        return redirect(url_for('budget.index'))

    ano = orcamento.ano
    mes = orcamento.mes
    db.session.delete(orcamento)
    db.session.commit()
    flash('Orçamento removido.', 'success')

    return redirect(url_for(
        'budget.index',
        ano=ano,
        mes=mes
    ))

