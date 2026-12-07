<%@ Page Title="Products" Language="C#" MasterPageFile="~/Site.Master" AutoEventWireup="true" CodeBehind="Products.aspx.cs" Inherits="Shop.WebForms.Products" %>
<asp:Content ID="Body" ContentPlaceHolderID="MainContent" runat="server">
    <h2><%: Title %></h2>
    <asp:Label ID="lblCount" runat="server" CssClass="count" />
    <asp:DropDownList ID="ddlCategory" runat="server" AutoPostBack="true" OnSelectedIndexChanged="ddlCategory_SelectedIndexChanged"
        DataTextField="Name" DataValueField="Id" />
    <asp:GridView ID="gvProducts" runat="server" AutoGenerateColumns="false" AllowPaging="true" PageSize="10" DataKeyNames="Id"
        OnPageIndexChanging="gvProducts_PageIndexChanging" OnRowCommand="gvProducts_RowCommand" CssClass="table">
        <Columns>
            <asp:BoundField DataField="Name" HeaderText="Name" />
            <asp:BoundField DataField="Price" HeaderText="Price" DataFormatString="{0:C}" />
            <asp:TemplateField HeaderText="Stock">
                <ItemTemplate>
                    <span class='<%# (int)Eval("Stock") > 0 ? "in" : "out" %>'><%# Eval("Stock") %></span>
                </ItemTemplate>
            </asp:TemplateField>
            <asp:HyperLinkField DataNavigateUrlFields="Id" DataNavigateUrlFormatString="~/Product.aspx?id={0}" Text="Details" />
            <asp:ButtonField CommandName="AddToCart" Text="Add" />
        </Columns>
        <EmptyDataTemplate>No products.</EmptyDataTemplate>
    </asp:GridView>
    <asp:Repeater ID="rptOffers" runat="server">
        <HeaderTemplate><ul class="offers"></HeaderTemplate>
        <ItemTemplate><li><%# Eval("Title") %> - <%# Eval("Discount", "{0:P0}") %></li></ItemTemplate>
        <FooterTemplate></ul></FooterTemplate>
    </asp:Repeater>
    <asp:SqlDataSource ID="sdsCategories" runat="server" ConnectionString="<%$ ConnectionStrings:Shop %>"
        SelectCommand="SELECT Id, Name FROM Categories WHERE Active = @active">
        <SelectParameters>
            <asp:Parameter Name="active" DefaultValue="1" Type="Boolean" />
        </SelectParameters>
    </asp:SqlDataSource>
    <telerik:RadGrid ID="rgLegacy" runat="server" />
</asp:Content>
