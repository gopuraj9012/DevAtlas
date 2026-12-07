namespace Shop.WebForms.Models
{
    public class Product
    {
        public int Id { get; set; }
        public string Name { get; set; }
        public decimal Price { get; set; }
        public int Stock { get; set; }
    }

    public class Category
    {
        public int Id { get; set; }
        public string Name { get; set; }
    }

    public class Offer
    {
        public string Title { get; set; }
        public decimal Discount { get; set; }
    }
}
